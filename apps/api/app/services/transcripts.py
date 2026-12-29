"""Transcript fetcher with two-stage fallback.

Stage 1 (free, fast):  ``youtube-transcript-api`` — pulls native captions
                       (auto-generated or manually uploaded).
Stage 2 (paid, robust): ``yt-dlp`` audio download → Groq Whisper Large V3.

Returns a normalized list of ``TranscriptSegment`` objects regardless of
which path produced them, plus a ``source`` tag the ingest layer stores
on the video row for analytics.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
from groq import AsyncGroq
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    NoTranscriptFound,
    TranscriptsDisabled,
    VideoUnavailable,
)

from app.config import settings
from app.services.youtube import download_audio

logger = logging.getLogger(__name__)

# Supadata free tier rate-limits concurrent requests — serialize all calls.
_supadata_sem = asyncio.Semaphore(1)

TranscriptSource = Literal["native_captions", "whisper_fallback"]


@dataclass(slots=True)
class TranscriptSegment:
    """One piece of timestamped transcript text."""

    text: str
    start: float           # seconds from video start
    duration: float        # seconds

    @property
    def end(self) -> float:
        return self.start + self.duration

    def to_dict(self) -> dict[str, float | str]:
        return {"text": self.text, "start": self.start, "duration": self.duration}


# ─── Stage 1: native captions ─────────────────────────────────────────────


def _apify_proxies() -> dict | None:
    """Return a proxies dict using Apify residential IPs, or None if unconfigured."""
    if not settings.apify_api_token:
        return None
    proxy_url = f"http://auto:{settings.apify_api_token}@proxy.apify.com:8000"
    return {"http": proxy_url, "https": proxy_url}


def _fetch_native_sync(video_id: str) -> list[TranscriptSegment]:
    """Blocking call — caller wraps in to_thread."""
    from app.services.youtube import _COOKIES_FILE

    kwargs: dict = {"languages": ["en", "en-US", "en-GB", "a.en"]}
    if _COOKIES_FILE:
        kwargs["cookies"] = _COOKIES_FILE

    proxies = _apify_proxies()
    if proxies:
        kwargs["proxies"] = proxies

    raw = YouTubeTranscriptApi.get_transcript(video_id, **kwargs)
    return [
        TranscriptSegment(
            text=seg["text"].replace("\n", " ").strip(),
            start=float(seg["start"]),
            duration=float(seg.get("duration", 0.0)),
        )
        for seg in raw
        if seg.get("text", "").strip()
    ]


async def fetch_native_captions(video_id: str) -> list[TranscriptSegment] | None:
    """Try the free path. Returns None if captions are unavailable."""
    try:
        return await asyncio.to_thread(_fetch_native_sync, video_id)
    except (TranscriptsDisabled, NoTranscriptFound, VideoUnavailable) as e:
        logger.info("native captions unavailable for %s: %s", video_id, type(e).__name__)
        return None
    except Exception as e:
        # Network blips, parse errors, etc. Fall through to Whisper.
        logger.warning("native captions errored for %s: %s", video_id, e)
        return None


# ─── Stage 2: Groq Whisper ────────────────────────────────────────────────


GROQ_WHISPER_MAX_BYTES = 24 * 1024 * 1024  # Groq caps at 25 MB; 24 leaves headroom


async def _whisper_transcribe(audio_path: Path) -> list[TranscriptSegment]:
    """Send a local audio file to Groq Whisper Large V3 with segment timestamps."""
    size = audio_path.stat().st_size
    if size > GROQ_WHISPER_MAX_BYTES:
        raise RuntimeError(
            f"audio file {audio_path.name} is {size / 1024 / 1024:.1f} MB — "
            f"exceeds Groq Whisper's 25 MB limit. Try a shorter video, or "
            f"chunk the audio (production work)."
        )
    client = AsyncGroq(api_key=settings.groq_api_key)
    with open(audio_path, "rb") as f:
        audio_bytes = f.read()
    response = await client.audio.transcriptions.create(
        file=(audio_path.name, audio_bytes),
        model=settings.groq_whisper_model,
        response_format="verbose_json",
        timestamp_granularities=["segment"],
        temperature=0.0,
    )
    # Groq returns either a pydantic model or a dict depending on SDK version.
    segments = getattr(response, "segments", None) or response.get("segments", [])  # type: ignore[union-attr]
    out: list[TranscriptSegment] = []
    for seg in segments:
        # Each seg has: id, start, end, text, ...
        text = (seg["text"] if isinstance(seg, dict) else seg.text).strip()
        if not text:
            continue
        start = float(seg["start"] if isinstance(seg, dict) else seg.start)
        end = float(seg["end"] if isinstance(seg, dict) else seg.end)
        out.append(TranscriptSegment(text=text, start=start, duration=max(end - start, 0.01)))
    return out


async def fetch_whisper_fallback(video_id: str) -> list[TranscriptSegment]:
    """Download audio + transcribe via Groq Whisper. Cleans up temp files."""
    with tempfile.TemporaryDirectory(prefix="creatorjoy_") as tmpdir:
        audio_path = await asyncio.to_thread(download_audio, video_id, tmpdir)
        return await _whisper_transcribe(audio_path)


# ─── Stage 1b: Supadata transcript API ───────────────────────────────────


def _parse_supadata_segments(payload: dict) -> list[TranscriptSegment]:
    """Extract millisecond-offset transcript segments from a 200 or completed job payload."""
    raw_items = payload.get("content")
    if raw_items is None and isinstance(payload.get("result"), dict):
        raw_items = payload["result"].get("content")
    if not isinstance(raw_items, list):
        return []

    segments: list[TranscriptSegment] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start_s = float(item.get("offset", 0)) / 1000.0
        dur_s = float(item.get("duration", 0)) / 1000.0
        segments.append(TranscriptSegment(text=text, start=start_s, duration=dur_s))
    return segments


async def fetch_supadata_transcript(video_id: str) -> list[TranscriptSegment]:
    """Stage 1b: Supadata universal transcript API with 429 retry and 202 job polling."""
    api_key = settings.supadata_api_key
    if not api_key:
        return []

    headers = {"x-api-key": api_key}
    params = {
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "text": "false",
        "mode": "auto",  # native captions first (1 credit), AI fallback (2 credits/min)
    }

    try:
        async with _supadata_sem, httpx.AsyncClient(timeout=30.0) as client:
            resp: httpx.Response | None = None
            for attempt in range(3):
                resp = await client.get(
                    "https://api.supadata.ai/v1/transcript",
                    headers=headers,
                    params=params,
                )
                if resp.status_code == 429 and attempt < 2:
                    wait_s = 2.0 * (attempt + 1)
                    logger.warning("Supadata 429 for %s; retrying in %.1fs", video_id, wait_s)
                    await asyncio.sleep(wait_s)
                    continue
                break

            if resp is None:
                return []

            if resp.status_code == 200:
                segments = _parse_supadata_segments(resp.json())
                logger.info("Supadata 200 for %s: %d segments", video_id, len(segments))
                return segments

            if resp.status_code == 202:
                job_id = resp.json().get("jobId")
                if not job_id:
                    logger.warning("Supadata 202 missing jobId for %s: %s", video_id, resp.text[:300])
                    return []
                logger.info("Supadata 202 async job %s for %s; polling...", job_id, video_id)
                for _ in range(30):  # up to ~60s
                    await asyncio.sleep(2.0)
                    poll = await client.get(
                        f"https://api.supadata.ai/v1/transcript/{job_id}",
                        headers=headers,
                    )
                    if poll.status_code != 200:
                        logger.warning("Supadata poll %s returned %s", job_id, poll.status_code)
                        continue
                    data = poll.json()
                    status = data.get("status")
                    if status == "completed":
                        segments = _parse_supadata_segments(data)
                        logger.info("Supadata job %s completed: %d segments", job_id, len(segments))
                        return segments
                    if status == "failed":
                        logger.warning("Supadata job %s failed for %s: %s", job_id, video_id, data)
                        return []
                logger.warning("Supadata job %s timed out for %s", job_id, video_id)
                return []

            logger.warning(
                "Supadata returned %s for %s: %s",
                resp.status_code,
                video_id,
                resp.text[:300],
            )
            return []
    except Exception as e:
        logger.warning("Supadata request failed for %s: %s", video_id, e)
        return []

# ─── Public API ───────────────────────────────────────────────────────────


TranscriptStageCallback = Callable[[str], Awaitable[None] | None]


async def _emit_stage(cb: TranscriptStageCallback | None, stage: str) -> None:
    if cb is None:
        return
    res = cb(stage)
    if inspect.isawaitable(res):
        await res


async def fetch_transcript(
    video_id: str,
    *,
    on_stage: TranscriptStageCallback | None = None,
) -> tuple[list[TranscriptSegment], TranscriptSource]:
    """Three-stage fetch. Native captions, Supadata API, then Whisper fallback.

    Raises if all paths fail — the ingest orchestrator turns that into a
    user-facing error.
    """
    # Stage 1: native captions via youtube-transcript-api
    native = await fetch_native_captions(video_id)
    if native:
        await _emit_stage(on_stage, "native_captions")
        return native, "native_captions"

    # Stage 1b: Supadata API — works from any server IP, no bot detection
    await _emit_stage(on_stage, "supadata")
    supadata = await fetch_supadata_transcript(video_id)
    if supadata:
        return supadata, "native_captions"

    # Stage 2: Whisper fallback via yt-dlp audio download
    logger.info("falling back to Whisper for %s", video_id)
    await _emit_stage(on_stage, "whisper_fallback")
    try:
        whisper = await asyncio.wait_for(fetch_whisper_fallback(video_id), timeout=90.0)
    except TimeoutError as err:
        raise RuntimeError(
            f"All transcript sources failed for {video_id}: "
            "native captions blocked, Supadata unavailable, yt-dlp timed out after 90s."
        ) from err
    return whisper, "whisper_fallback"
