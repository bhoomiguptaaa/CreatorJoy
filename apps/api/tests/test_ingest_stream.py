"""Unit tests for SSE ingestion progress stream and cache/latency telemetry."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes.ingest import router as ingest_router
from app.services.ingest import ingest_video
from app.services.transcripts import TranscriptSegment
from app.services.youtube import VideoInfo


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_line = line.split(":", 1)[1].strip()
        if data_line:
            events.append((event_name, json.loads(data_line)))
    return events


async def test_ingest_video_cache_hit_emits_telemetry() -> None:
    now = datetime.now(UTC)
    pool = MagicMock()
    pool.fetchrow = AsyncMock(
        return_value={
            "video_id": "ok-plXXHlWw",
            "url": "https://www.youtube.com/watch?v=ok-plXXHlWw",
            "title": "HTML in 100 Seconds",
            "channel_name": "Fireship",
            "channel_id": "UCsBjURrPoezykLs9EqgamOA",
            "follower_count": 4370000,
            "view_count": 812000,
            "like_count": 34000,
            "comment_count": 667,
            "engagement_rate": 4.27,
            "duration_seconds": 154,
            "upload_date": date(2021, 12, 3),
            "thumbnail_url": "https://i.ytimg.com/vi/ok-plXXHlWw/maxresdefault.jpg",
            "language": "en",
            "transcript_source": "native_captions",
            "ingested_at": now,
            "last_refreshed_at": now,
            "chunk_count": 7,
        }
    )
    embedder = MagicMock()
    events: list[dict] = []

    meta = await ingest_video(
        pool,
        embedder,
        "https://www.youtube.com/watch?v=ok-plXXHlWw",
        on_progress=events.append,
    )

    assert meta.cache_hit is True
    assert meta.ingest_ms is not None and meta.ingest_ms >= 0
    assert meta.chunk_count == 7
    assert [e["stage"] for e in events] == ["cache_check", "cache_hit"]
    assert events[-1]["cache_hit"] is True


async def test_ingest_video_fresh_emits_all_stages_and_telemetry() -> None:
    now = datetime.now(UTC)
    conn = MagicMock()
    conn.transaction.return_value.__aenter__ = AsyncMock(return_value=None)
    conn.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    conn.fetchval = AsyncMock(return_value=now)
    conn.execute = AsyncMock()
    conn.executemany = AsyncMock()

    pool = MagicMock()
    pool.fetchrow = AsyncMock(return_value=None)
    pool.execute = AsyncMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    embedder = MagicMock()
    embedder.embed.side_effect = lambda texts: [[0.1] * 384 for _ in texts]

    fake_info = VideoInfo(
        video_id="ok-plXXHlWw",
        url="https://www.youtube.com/watch?v=ok-plXXHlWw",
        title="HTML in 100 Seconds",
        channel_name="Fireship",
        channel_id="UCsBjURrPoezykLs9EqgamOA",
        follower_count=4370000,
        view_count=812000,
        like_count=34000,
        comment_count=667,
        duration_seconds=154,
        upload_date=date(2021, 12, 3),
        thumbnail_url="https://i.ytimg.com/vi/ok-plXXHlWw/maxresdefault.jpg",
        description="HTML overview",
        tags=["html"],
        language="en",
    )
    fake_segments = [
        TranscriptSegment(text="Hypertext markup language", start=0.0, duration=3.0),
        TranscriptSegment(text="defines structure of a webpage.", start=3.0, duration=4.0),
        TranscriptSegment(text="Tags wrap content.", start=18.0, duration=5.0),
    ]
    events: list[dict] = []

    with (
        patch("app.services.ingest.youtube.fetch_video_info_ytapi", return_value=fake_info),
        patch(
            "app.services.ingest.fetch_transcript",
            new=AsyncMock(return_value=(fake_segments, "native_captions")),
        ),
    ):
        meta = await ingest_video(
            pool,
            embedder,
            "https://www.youtube.com/watch?v=ok-plXXHlWw",
            on_progress=events.append,
        )

    assert meta.cache_hit is False
    assert meta.ingest_ms is not None and meta.ingest_ms >= 0
    assert meta.chunk_count == 2
    assert [e["stage"] for e in events] == [
        "cache_check",
        "metadata",
        "transcript",
        "chunking",
        "embedding",
        "saving",
    ]
    assert events[3]["chunk_count"] == 2


def test_ingest_stream_and_post_endpoints_sequence() -> None:
    app = FastAPI()
    app.include_router(ingest_router, prefix="/api")
    app.state.db_pool = MagicMock()
    app.state.embedder = MagicMock()

    now = datetime.now(UTC)

    async def fake_ingest(pool, embedder, url_or_id, *, on_progress=None):
        is_a = "ok-plXXHlWw" in url_or_id
        vid = "ok-plXXHlWw" if is_a else "x7X9w_GIm1s"
        if on_progress:
            await on_progress({"stage": "cache_check", "message": "Checking cache…"})
            await on_progress(
                {
                    "stage": "cache_hit",
                    "message": "Loaded from 24h cache",
                    "cache_hit": True,
                    "ingest_ms": 12,
                    "chunk_count": 6,
                }
            )
        from app.schemas import VideoMetadata

        return VideoMetadata(
            video_id=vid,
            url=url_or_id,
            title="Video A" if is_a else "Video B",
            channel_name="Fireship",
            view_count=1000,
            like_count=50,
            comment_count=5,
            engagement_rate=5.5,
            ingested_at=now,
            cache_hit=True,
            ingest_ms=12,
            chunk_count=6,
        )

    with patch("app.routes.ingest.ingest_video", side_effect=fake_ingest):
        client = TestClient(app)

        # SSE GET /api/ingest/stream
        resp = client.get(
            "/api/ingest/stream",
            params={
                "url_a": "https://www.youtube.com/watch?v=ok-plXXHlWw",
                "url_b": "https://www.youtube.com/watch?v=x7X9w_GIm1s",
            },
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        parsed = _parse_sse(resp.text)
        event_names = [name for name, _ in parsed]
        assert event_names == [
            "progress",
            "progress",
            "video_done",
            "progress",
            "progress",
            "video_done",
            "done",
        ]
        assert parsed[2][1]["video_label"] == "A"
        assert parsed[2][1]["video"]["cache_hit"] is True
        assert parsed[5][1]["video_label"] == "B"
        assert parsed[6][1]["video_a"]["video_id"] == "ok-plXXHlWw"
        assert parsed[6][1]["video_b"]["video_id"] == "x7X9w_GIm1s"

        # Backward-compatible POST /api/ingest
        post_resp = client.post(
            "/api/ingest",
            json={
                "url_a": "https://www.youtube.com/watch?v=ok-plXXHlWw",
                "url_b": "https://www.youtube.com/watch?v=x7X9w_GIm1s",
            },
        )
        assert post_resp.status_code == 200
        body = post_resp.json()
        assert body["video_a"]["cache_hit"] is True
        assert body["video_b"]["chunk_count"] == 6


def test_ingest_stream_emits_error_event_on_failure() -> None:
    app = FastAPI()
    app.include_router(ingest_router, prefix="/api")
    app.state.db_pool = MagicMock()
    app.state.embedder = MagicMock()

    with patch(
        "app.routes.ingest.ingest_video",
        side_effect=RuntimeError("transcript unavailable"),
    ):
        client = TestClient(app)
        resp = client.get(
            "/api/ingest/stream",
            params={
                "url_a": "https://www.youtube.com/watch?v=ok-plXXHlWw",
                "url_b": "https://www.youtube.com/watch?v=x7X9w_GIm1s",
            },
        )
        assert resp.status_code == 200
        parsed = _parse_sse(resp.text)
        assert len(parsed) == 1
        assert parsed[0][0] == "error"
        assert "transcript unavailable" in parsed[0][1]["error"]
        assert SimpleNamespace(**parsed[0][1]).error.startswith("video A:")
