"""Owner-scoped audience retention curves & transcript drop-off alignment (/api/retention)."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.schemas import (
    RetentionCurveOut,
    RetentionDropOff,
    RetentionImportRequest,
    RetentionPoint,
)
from app.services.youtube import InvalidYouTubeUrlError, extract_video_id

router = APIRouter()

MAX_RETENTION_POINTS = 2000
_EXCERPT_CHAR_CAP = 280
_MAX_FALLBACK_DISTANCE_SEC = 15.0
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")

_RETENTION_COLUMNS = """
    id::text AS id,
    owner_id,
    video_id,
    source,
    duration_seconds,
    points_json,
    created_at,
    updated_at
"""


def _normalize_video_id(raw: str) -> str:
    cleaned = raw.strip()
    if "youtube.com" in cleaned.lower() or "youtu.be" in cleaned.lower():
        try:
            return extract_video_id(cleaned)
        except InvalidYouTubeUrlError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid YouTube video_id/URL: {exc}",
            ) from exc

    if not _VIDEO_ID_RE.match(cleaned):
        raise HTTPException(
            status_code=422,
            detail="Invalid video_id format",
        )
    return cleaned


def _validate_point_bounds(t_sec: int, retention_pct: float) -> RetentionPoint:
    if t_sec < 0 or t_sec > 86400:
        raise HTTPException(
            status_code=422,
            detail=f"t_sec out of bounds (0..86400): {t_sec}",
        )
    if not math.isfinite(retention_pct) or retention_pct < 0.0 or retention_pct > 100.0:
        raise HTTPException(
            status_code=422,
            detail=f"retention_pct out of bounds (0..100): {retention_pct}",
        )
    return RetentionPoint(t_sec=t_sec, retention_pct=round(float(retention_pct), 4))


def normalize_retention_points(
    raw_points: Sequence[RetentionPoint],
) -> list[RetentionPoint]:
    """Validate bounds, cap count, deduplicate by t_sec, and sort ascending."""
    if not raw_points:
        raise HTTPException(
            status_code=422,
            detail="Retention curve must include at least 1 point",
        )
    if len(raw_points) > MAX_RETENTION_POINTS:
        raise HTTPException(
            status_code=422,
            detail=f"Retention curve exceeds maximum of {MAX_RETENTION_POINTS} points",
        )

    by_time: dict[int, RetentionPoint] = {}
    for pt in raw_points:
        checked = _validate_point_bounds(pt.t_sec, pt.retention_pct)
        by_time[checked.t_sec] = checked

    return [by_time[t] for t in sorted(by_time)]


def parse_retention_csv(csv_text: str) -> list[RetentionPoint]:
    """Parse headered or headerless two-column CSV into normalized RetentionPoints."""
    text = csv_text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="CSV retention payload is empty")

    reader = csv.reader(io.StringIO(text))
    rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    if not rows:
        raise HTTPException(status_code=422, detail="CSV retention payload has no rows")

    first = [c.strip().lower() for c in rows[0]]
    has_header = False
    t_idx = 0
    pct_idx = 1

    if any(not _looks_numeric(cell) for cell in first[:2]):
        has_header = True
        time_aliases = {"t_sec", "t", "sec", "secs", "second", "seconds", "time", "timestamp"}
        pct_aliases = {
            "retention_pct",
            "retention",
            "pct",
            "percent",
            "percentage",
            "audience_retention",
        }
        t_matches = [i for i, h in enumerate(first) if h in time_aliases]
        p_matches = [i for i, h in enumerate(first) if h in pct_aliases]
        if t_matches and p_matches:
            t_idx = t_matches[0]
            pct_idx = p_matches[0]
        elif len(first) < 2:
            raise HTTPException(
                status_code=422,
                detail="CSV must contain at least two columns (t_sec, retention_pct)",
            )

    data_rows = rows[1:] if has_header else rows
    if len(data_rows) > MAX_RETENTION_POINTS:
        raise HTTPException(
            status_code=422,
            detail=f"Retention CSV exceeds maximum of {MAX_RETENTION_POINTS} rows",
        )

    parsed: list[RetentionPoint] = []
    for row_num, row in enumerate(data_rows, start=2 if has_header else 1):
        if len(row) <= max(t_idx, pct_idx):
            raise HTTPException(
                status_code=422,
                detail=f"CSV row {row_num} has too few columns",
            )
        try:
            t_val = int(float(row[t_idx].strip()))
            pct_val = float(row[pct_idx].strip().rstrip("%"))
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"CSV row {row_num} contains non-numeric retention data",
            ) from exc
        parsed.append(_validate_point_bounds(t_val, pct_val))

    return normalize_retention_points(parsed)


def _looks_numeric(value: str) -> bool:
    try:
        float(value.rstrip("%"))
        return True
    except ValueError:
        return False


def format_timestamp_tag(seconds: int) -> str:
    """Format seconds into a readable timestamp citation tag like [0:15]."""
    clean = max(0, int(seconds))
    hours, rem = divmod(clean, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"[{hours}:{minutes:02d}:{secs:02d}]"
    return f"[{minutes}:{secs:02d}]"


def detect_drop_offs(
    points: Sequence[RetentionPoint],
    *,
    threshold_pct: float = 3.0,
    max_results: int = 5,
) -> list[dict[str, Any]]:
    """Identify the steepest consecutive retention drop-off segments."""
    if len(points) < 2:
        return []

    candidates: list[dict[str, Any]] = []
    for prev_pt, curr_pt in zip(points, points[1:], strict=False):
        delta = curr_pt.retention_pct - prev_pt.retention_pct
        if delta < 0 and (-delta) >= threshold_pct:
            candidates.append(
                {
                    "start_sec": prev_pt.t_sec,
                    "end_sec": curr_pt.t_sec,
                    "from_pct": round(prev_pt.retention_pct, 2),
                    "to_pct": round(curr_pt.retention_pct, 2),
                    "drop_pct": round(-delta, 2),
                    "delta_pct": round(delta, 2),
                }
            )

    candidates.sort(key=lambda item: (-item["drop_pct"], item["start_sec"]))
    return candidates[:max_results]


def _distance_to_chunk(chunk: dict[str, Any], target_sec: float) -> float:
    c_start = float(chunk["start_time"])
    c_end = float(chunk["end_time"])
    if c_start <= target_sec <= c_end:
        return 0.0
    return min(abs(target_sec - c_start), abs(target_sec - c_end))


def align_drop_offs_with_chunks(
    drop_offs: Sequence[dict[str, Any]],
    chunks: Sequence[dict[str, Any]],
) -> list[RetentionDropOff]:
    """Align detected drop-offs against stored transcript chunks at that timestamp."""
    aligned: list[RetentionDropOff] = []

    for drop in drop_offs:
        start_sec = int(drop["start_sec"])
        end_sec = int(drop["end_sec"])
        mid = (start_sec + end_sec) / 2.0

        matched_chunk: dict[str, Any] | None = None
        overlapping = [
            c
            for c in chunks
            if float(c["start_time"]) <= end_sec and float(c["end_time"]) >= start_sec
        ]
        if overlapping:
            matched_chunk = min(
                overlapping,
                key=lambda c: (
                    0
                    if float(c["start_time"]) <= mid <= float(c["end_time"])
                    else 1,
                    float(c["end_time"]) - float(c["start_time"]),
                    abs(((float(c["start_time"]) + float(c["end_time"])) / 2.0) - mid),
                ),
            )
        elif chunks:
            nearest = min(chunks, key=lambda c: _distance_to_chunk(c, mid))
            if _distance_to_chunk(nearest, mid) <= _MAX_FALLBACK_DISTANCE_SEC:
                matched_chunk = nearest

        if matched_chunk is not None:
            c_start = float(matched_chunk["start_time"])
            c_end = float(matched_chunk["end_time"])
            cite_sec = int(max(c_start, min(c_end, round(mid))))
            raw_text = str(matched_chunk.get("text") or "").strip()
            excerpt = (
                f"{raw_text[: _EXCERPT_CHAR_CAP - 3].rstrip()}..."
                if len(raw_text) > _EXCERPT_CHAR_CAP
                else raw_text
            )
            aligned.append(
                RetentionDropOff(
                    start_sec=start_sec,
                    end_sec=end_sec,
                    from_pct=drop["from_pct"],
                    to_pct=drop["to_pct"],
                    drop_pct=drop["drop_pct"],
                    delta_pct=drop["delta_pct"],
                    citation_tag=format_timestamp_tag(cite_sec),
                    chunk_id=str(matched_chunk["chunk_id"]),
                    chunk_start_sec=c_start,
                    chunk_end_sec=c_end,
                    chunk_type=str(matched_chunk.get("chunk_type") or "body"),
                    transcript_excerpt=excerpt or None,
                )
            )
        else:
            aligned.append(
                RetentionDropOff(
                    start_sec=start_sec,
                    end_sec=end_sec,
                    from_pct=drop["from_pct"],
                    to_pct=drop["to_pct"],
                    drop_pct=drop["drop_pct"],
                    delta_pct=drop["delta_pct"],
                )
            )

    return aligned


def _parse_points_json(raw_json: Any) -> list[RetentionPoint]:
    data = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
    if not isinstance(data, list):
        return []
    return [RetentionPoint(**item) for item in data]


async def _fetch_video_chunks(pool: Any, video_id: str) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        SELECT chunk_id::text AS chunk_id,
               text,
               start_time::float AS start_time,
               end_time::float AS end_time,
               chunk_type
        FROM chunks
        WHERE video_id = $1
        ORDER BY start_time ASC
        """,
        video_id,
    )
    return [dict(r) for r in rows]


def _row_to_retention_out(
    row: Any,
    chunks: Sequence[dict[str, Any]],
    *,
    threshold_pct: float,
    max_dropoffs: int,
) -> RetentionCurveOut:
    points = _parse_points_json(row["points_json"])
    raw_drops = detect_drop_offs(
        points, threshold_pct=threshold_pct, max_results=max_dropoffs
    )
    aligned = align_drop_offs_with_chunks(raw_drops, chunks)
    return RetentionCurveOut(
        id=str(row["id"]),
        owner_id=row["owner_id"],
        video_id=row["video_id"],
        source=row["source"],
        duration_seconds=row["duration_seconds"],
        points=points,
        drop_offs=aligned,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.post("/retention/import", response_model=RetentionCurveOut)
async def import_retention_curve(
    body: RetentionImportRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> RetentionCurveOut:
    """Import or update an owner-scoped retention curve and align drop-offs to transcript."""
    video_id = _normalize_video_id(body.video_id)

    if body.points is not None:
        points = normalize_retention_points(body.points)
    elif body.csv_text is not None:
        points = parse_retention_csv(body.csv_text)
    else:
        raise HTTPException(
            status_code=422,
            detail="Provide either points or csv_text",
        )

    points_payload = json.dumps(
        [{"t_sec": p.t_sec, "retention_pct": p.retention_pct} for p in points]
    )

    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        INSERT INTO retention_curves (
            owner_id, video_id, source, duration_seconds, points_json
        )
        VALUES ($1, $2, $3, $4, $5::jsonb)
        ON CONFLICT (owner_id, video_id) DO UPDATE
        SET source = EXCLUDED.source,
            duration_seconds = EXCLUDED.duration_seconds,
            points_json = EXCLUDED.points_json,
            updated_at = NOW()
        RETURNING {_RETENTION_COLUMNS}
        """,
        current_user.id,
        video_id,
        body.source,
        body.duration_seconds,
        points_payload,
    )
    chunks = await _fetch_video_chunks(pool, video_id)
    return _row_to_retention_out(
        row,
        chunks,
        threshold_pct=body.drop_threshold_pct,
        max_dropoffs=body.max_dropoffs,
    )


@router.get("/retention/{video_id}", response_model=RetentionCurveOut)
async def get_retention_curve(
    video_id: str,
    request: Request,
    threshold_pct: float = Query(default=3.0, ge=0.5, le=100.0),
    max_dropoffs: int = Query(default=5, ge=1, le=20),
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> RetentionCurveOut:
    """Fetch the authenticated owner's retention curve and transcript-aligned drop-offs."""
    clean_video_id = _normalize_video_id(video_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        SELECT {_RETENTION_COLUMNS}
        FROM retention_curves
        WHERE owner_id = $1 AND video_id = $2
        """,
        current_user.id,
        clean_video_id,
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retention curve not found",
        )

    chunks = await _fetch_video_chunks(pool, clean_video_id)
    return _row_to_retention_out(
        row,
        chunks,
        threshold_pct=threshold_pct,
        max_dropoffs=max_dropoffs,
    )


@router.delete("/retention/{video_id}")
async def delete_retention_curve(
    video_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Delete a retention curve owned by current_user; return 404 otherwise."""
    clean_video_id = _normalize_video_id(video_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        """
        SELECT id::text AS id, owner_id
        FROM retention_curves
        WHERE owner_id = $1 AND video_id = $2
        """,
        current_user.id,
        clean_video_id,
    )
    if not row or row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retention curve not found",
        )

    await pool.execute(
        "DELETE FROM retention_curves WHERE owner_id = $1 AND video_id = $2",
        current_user.id,
        clean_video_id,
    )
    return {"deleted": True, "video_id": clean_video_id}
