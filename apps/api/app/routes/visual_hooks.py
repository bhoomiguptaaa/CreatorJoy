"""Owner-scoped visual hook analysis (/api/visual-hooks) with 30-day retention."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.routes.retention import (
    _fetch_video_chunks,
    _normalize_video_id,
    _parse_points_json,
    align_drop_offs_with_chunks,
    detect_drop_offs,
    format_timestamp_tag,
)
from app.schemas import (
    HookPacingTag,
    RetentionDropOff,
    VisualHookAnalysisOut,
    VisualHookAnalyzeRequest,
    VisualHookFrameInput,
    VisualHookFrameOut,
    VisualHookSummaryOut,
)

router = APIRouter()

MAX_VISUAL_HOOK_FRAMES = 24
SCENE_CUT_THRESHOLD = 0.35
VISUAL_HOOK_RETENTION_DAYS = 30

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_QUESTION_OCR_RE = re.compile(
    r"(\?|^\s*(how|why|what|which|when|can|should|will|kya|kaise|kyun)\b)",
    re.IGNORECASE,
)
_PROOF_OCR_RE = re.compile(
    r"(\d+\s*%|before|after|result|proof|tested|bench|\$\d+|\d+x)",
    re.IGNORECASE,
)

_VISUAL_HOOK_COLUMNS = """
    id::text AS id,
    owner_id,
    video_id,
    source,
    window_seconds,
    frames_json,
    summary_json,
    created_at,
    updated_at,
    expires_at
"""


def _clean_descriptor(raw: str) -> str:
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _infer_hook_tag(
    *,
    explicit_tag: HookPacingTag | None,
    ocr_summary: str,
    framing_note: str,
    is_scene_cut: bool,
) -> HookPacingTag:
    if explicit_tag is not None:
        return explicit_tag
    combined = f"{ocr_summary} {framing_note}".strip()
    if ocr_summary and _QUESTION_OCR_RE.search(ocr_summary):
        return "question_card"
    if combined and _PROOF_OCR_RE.search(combined):
        return "proof_flash"
    if is_scene_cut:
        return "pattern_interrupt"
    return "static_intro"


def _normalize_frame_inputs(body: VisualHookAnalyzeRequest) -> list[VisualHookFrameInput]:
    raw_frames: list[VisualHookFrameInput] = []
    if body.frames is not None:
        raw_frames = list(body.frames)
    elif body.timestamps_sec is not None:
        raw_frames = [
            VisualHookFrameInput(t_sec=float(ts), scene_cut_score=0.0)
            for ts in body.timestamps_sec
        ]
    else:
        raise HTTPException(
            status_code=422,
            detail="Provide either frames or timestamps_sec",
        )

    if not raw_frames:
        raise HTTPException(
            status_code=422,
            detail="Visual hook analysis requires at least 1 frame or timestamp",
        )
    if len(raw_frames) > MAX_VISUAL_HOOK_FRAMES:
        raise HTTPException(
            status_code=422,
            detail=f"Frame count exceeds maximum of {MAX_VISUAL_HOOK_FRAMES} entries",
        )

    cleaned_frames: list[VisualHookFrameInput] = []
    for frame in raw_frames:
        if not math.isfinite(frame.t_sec) or frame.t_sec < 0.0 or frame.t_sec > 120.0:
            raise HTTPException(
                status_code=422,
                detail=f"t_sec out of bounds (0..120): {frame.t_sec}",
            )
        if (
            not math.isfinite(frame.scene_cut_score)
            or frame.scene_cut_score < 0.0
            or frame.scene_cut_score > 1.0
        ):
            raise HTTPException(
                status_code=422,
                detail=f"scene_cut_score out of bounds (0..1): {frame.scene_cut_score}",
            )
        cleaned_frames.append(
            VisualHookFrameInput(
                t_sec=round(float(frame.t_sec), 2),
                scene_cut_score=round(float(frame.scene_cut_score), 3),
                ocr_summary=_clean_descriptor(frame.ocr_summary)[:400],
                framing_note=_clean_descriptor(frame.framing_note)[:300],
                hook_pattern_tag=frame.hook_pattern_tag,
            )
        )

    cleaned_frames.sort(key=lambda f: f.t_sec)
    return cleaned_frames


def analyze_visual_hook_frames(
    *,
    frames: Sequence[VisualHookFrameInput],
    source: str,
    window_seconds: int,
    aligned_drop_offs: Sequence[RetentionDropOff],
    has_retention_curve: bool,
    has_transcript_chunks: bool,
) -> tuple[list[VisualHookFrameOut], VisualHookSummaryOut, list[str], str]:
    """Compute scene-cut density, pacing tags, visual payoff, and F3 disclosures."""
    frame_outs: list[VisualHookFrameOut] = []
    tag_counts: Counter[HookPacingTag] = Counter()
    scene_cut_count = 0
    ocr_frame_count = 0
    earliest_payoff_sec: float | None = None
    earliest_payoff_note: str | None = None

    for f in frames:
        is_cut = f.scene_cut_score >= SCENE_CUT_THRESHOLD
        if is_cut:
            scene_cut_count += 1
        if f.ocr_summary:
            ocr_frame_count += 1
        tag = _infer_hook_tag(
            explicit_tag=f.hook_pattern_tag,
            ocr_summary=f.ocr_summary,
            framing_note=f.framing_note,
            is_scene_cut=is_cut,
        )
        tag_counts[tag] += 1
        citation_tag = format_timestamp_tag(int(round(f.t_sec)))

        if earliest_payoff_sec is None and (
            f.ocr_summary or tag in {"proof_flash", "question_card"}
        ):
            earliest_payoff_sec = f.t_sec
            earliest_payoff_note = f.ocr_summary or f.framing_note or tag

        frame_outs.append(
            VisualHookFrameOut(
                t_sec=f.t_sec,
                scene_cut_score=f.scene_cut_score,
                is_scene_cut=is_cut,
                ocr_summary=f.ocr_summary,
                framing_note=f.framing_note,
                hook_pattern_tag=tag,
                citation_tag=citation_tag,
            )
        )

    cut_density = round((scene_cut_count / max(1, window_seconds)) * 10.0, 2)

    non_static = [
        (tag, cnt) for tag, cnt in tag_counts.items() if tag != "static_intro"
    ]
    if scene_cut_count >= 2 or cut_density >= 1.5:
        dominant_tag: HookPacingTag = "pattern_interrupt"
    elif non_static:
        non_static.sort(key=lambda item: (-item[1], item[0]))
        dominant_tag = non_static[0][0]
    else:
        dominant_tag = "static_intro"

    observations = [
        (
            f"Detected {scene_cut_count} scene cut(s) across {len(frame_outs)} sampled frames "
            f"in the opening {window_seconds}s ({cut_density:.2f} cuts per 10s)."
        ),
        f"Dominant opening visual pacing pattern: {dominant_tag}.",
    ]
    if earliest_payoff_sec is not None:
        observations.append(
            f"Earliest on-screen visual payoff/overlay observed at {earliest_payoff_sec:.1f}s "
            f"({earliest_payoff_note})."
        )
    if aligned_drop_offs:
        top_drop = aligned_drop_offs[0]
        ref = top_drop.citation_tag or format_timestamp_tag(top_drop.start_sec)
        observations.append(
            f"Early retention drop of -{top_drop.drop_pct:.1f}% occurred between "
            f"{top_drop.start_sec}s–{top_drop.end_sec}s {ref}."
        )

    missing_data: list[str] = []
    if source == "manifest" or ocr_frame_count == 0:
        missing_data.append(
            "No on-screen text/OCR descriptors were provided for sampled frames; overlay hook text could not be evaluated."
        )
    if not has_retention_curve:
        missing_data.append(
            "No owner retention curve stored for this video; visual pacing could not be aligned with early viewer drop-offs."
        )
    if not has_transcript_chunks:
        missing_data.append(
            "No ingested transcript chunks found for this video; spoken-transcript citations at drop-offs are unavailable."
        )
    missing_data.append(
        "Impression CTR, thumbnail contrast benchmarks, and audience demographics are unavailable."
    )

    epistemic_note = (
        "Visual hook descriptors are observational metadata retained for 30 days (no raw video "
        "or image binaries stored). Cut cadence and overlays suggest testable pacing hypotheses — "
        "they do not establish single-factor causation or guarantee views or retention."
    )

    summary = VisualHookSummaryOut(
        frame_count=len(frame_outs),
        scene_cut_count=scene_cut_count,
        cut_density_per_10s=cut_density,
        dominant_pacing_tag=dominant_tag,
        earliest_payoff_sec=earliest_payoff_sec,
        earliest_payoff_note=earliest_payoff_note,
        ocr_frame_count=ocr_frame_count,
        aligned_drop_offs=list(aligned_drop_offs),
        observations=observations,
    )
    return frame_outs, summary, missing_data, epistemic_note


def _row_to_visual_hook_out(row: Any) -> VisualHookAnalysisOut:
    raw_frames = row["frames_json"]
    if isinstance(raw_frames, str):
        raw_frames = json.loads(raw_frames)
    raw_summary = row["summary_json"]
    if isinstance(raw_summary, str):
        raw_summary = json.loads(raw_summary)

    frames = [VisualHookFrameOut(**item) for item in raw_frames]
    summary = VisualHookSummaryOut(**raw_summary["summary"])
    missing_data = list(raw_summary.get("missing_data") or [])
    epistemic_note = str(raw_summary.get("epistemic_note") or "")

    return VisualHookAnalysisOut(
        id=str(row["id"]),
        owner_id=row["owner_id"],
        video_id=row["video_id"],
        source=row["source"],
        window_seconds=int(row["window_seconds"]),
        frames=frames,
        summary=summary,
        missing_data=missing_data,
        epistemic_note=epistemic_note,
        retention_days=VISUAL_HOOK_RETENTION_DAYS,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
    )


async def purge_expired_visual_hooks(pool: Any) -> dict[str, int]:
    """Delete visual_hook_analyses rows past their 30-day retention cap."""
    deleted = await pool.fetch(
        """
        DELETE FROM visual_hook_analyses
        WHERE expires_at <= NOW()
        RETURNING id::text AS id
        """
    )
    return {"deleted_analyses": len(deleted)}


@router.post("/visual-hooks/analyze", response_model=VisualHookAnalysisOut)
async def analyze_visual_hooks(
    body: VisualHookAnalyzeRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> VisualHookAnalysisOut:
    """Analyze bounded opening-window frame descriptors and optionally align retention."""
    video_id = _normalize_video_id(body.video_id)
    cleaned_frames = _normalize_frame_inputs(body)
    pool = get_pool(request.app)

    curve_row = await pool.fetchrow(
        """
        SELECT points_json
        FROM retention_curves
        WHERE owner_id = $1 AND video_id = $2
        """,
        current_user.id,
        video_id,
    )
    chunks = await _fetch_video_chunks(pool, video_id)

    aligned_drops: list[RetentionDropOff] = []
    if curve_row is not None:
        pts = _parse_points_json(curve_row["points_json"])
        early_drops = [
            d
            for d in detect_drop_offs(pts, threshold_pct=3.0, max_results=5)
            if int(d["start_sec"]) <= body.window_seconds
        ]
        aligned_drops = align_drop_offs_with_chunks(early_drops, chunks)

    frame_outs, summary, missing_data, epistemic_note = analyze_visual_hook_frames(
        frames=cleaned_frames,
        source=body.source,
        window_seconds=body.window_seconds,
        aligned_drop_offs=aligned_drops,
        has_retention_curve=curve_row is not None,
        has_transcript_chunks=bool(chunks),
    )

    frames_payload = json.dumps([f.model_dump() for f in frame_outs])
    summary_payload = json.dumps(
        {
            "summary": summary.model_dump(),
            "missing_data": missing_data,
            "epistemic_note": epistemic_note,
        }
    )
    expires_at = datetime.now(UTC) + timedelta(days=VISUAL_HOOK_RETENTION_DAYS)

    row = await pool.fetchrow(
        f"""
        INSERT INTO visual_hook_analyses (
            owner_id, video_id, source, window_seconds,
            frames_json, summary_json, expires_at
        )
        VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7)
        ON CONFLICT (owner_id, video_id) DO UPDATE
        SET source = EXCLUDED.source,
            window_seconds = EXCLUDED.window_seconds,
            frames_json = EXCLUDED.frames_json,
            summary_json = EXCLUDED.summary_json,
            expires_at = EXCLUDED.expires_at,
            updated_at = NOW()
        RETURNING {_VISUAL_HOOK_COLUMNS}
        """,
        current_user.id,
        video_id,
        body.source,
        body.window_seconds,
        frames_payload,
        summary_payload,
        expires_at,
    )
    return _row_to_visual_hook_out(row)


@router.get("/visual-hooks/{video_id}", response_model=VisualHookAnalysisOut)
async def get_visual_hooks(
    video_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> VisualHookAnalysisOut:
    """Return owner's non-expired visual hook analysis for video_id; 404 otherwise."""
    clean_video_id = _normalize_video_id(video_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        SELECT {_VISUAL_HOOK_COLUMNS}
        FROM visual_hook_analyses
        WHERE owner_id = $1 AND video_id = $2 AND expires_at > NOW()
        """,
        current_user.id,
        clean_video_id,
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visual hook analysis not found",
        )
    return _row_to_visual_hook_out(row)


@router.delete("/visual-hooks/{video_id}")
async def delete_visual_hooks(
    video_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Hard-delete owner's visual hook analysis for video_id; 404 otherwise."""
    clean_video_id = _normalize_video_id(video_id)
    pool = get_pool(request.app)
    deleted_rows = await pool.fetch(
        """
        DELETE FROM visual_hook_analyses
        WHERE owner_id = $1 AND video_id = $2
        RETURNING id::text AS id
        """,
        current_user.id,
        clean_video_id,
    )
    if not deleted_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visual hook analysis not found",
        )
    return {"deleted": True, "video_id": clean_video_id}
