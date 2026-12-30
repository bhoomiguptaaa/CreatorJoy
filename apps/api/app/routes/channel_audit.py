"""Owner-scoped channel audit across 20 to 50 videos (/api/channels/{connection_id}/audit)."""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.routes.channels import _CHANNEL_PUBLIC_COLUMNS, _validate_uuid
from app.routes.prepublish import _fetch_chunks_for_owned_videos, _fetch_owned_retention_curves
from app.routes.retention import (
    _parse_points_json,
    align_drop_offs_with_chunks,
    detect_drop_offs,
    format_timestamp_tag,
)
from app.schemas import (
    ChannelAuditDistribution,
    ChannelAuditExample,
    ChannelAuditOut,
    ChannelAuditPattern,
)

router = APIRouter()

MIN_AUDIT_LIMIT = 20
MAX_AUDIT_LIMIT = 50

_HOWTO_RE = re.compile(r"\b(how\s+to|guide|tutorial|step[\s-]by[\s-]step|setup)\b", re.IGNORECASE)
_COMPARISON_RE = re.compile(r"\b(vs\.?|versus|compare|comparison)\b", re.IGNORECASE)
_NUMBER_LIST_RE = re.compile(r"\b\d+\b")
_QUESTION_RE = re.compile(r"(\?|^\s*(how|why|what|which|when|where|can|is|are|do|does)\b)", re.IGNORECASE)


def _clamp_audit_limit(limit: int) -> int:
    return max(MIN_AUDIT_LIMIT, min(MAX_AUDIT_LIMIT, limit))


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = (len(sorted_vals) - 1) * pct
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return float(sorted_vals[lo])
    frac = idx - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _engagement_rate(video: dict[str, Any]) -> float:
    views = int(video.get("view_count") or 0)
    if views <= 0:
        return 0.0
    likes = int(video.get("like_count") or 0)
    comments = int(video.get("comment_count") or 0)
    return round(((likes + comments) / views) * 100.0, 2)


def _classify_title_format(title: str) -> str:
    if _COMPARISON_RE.search(title):
        return "comparison"
    if _HOWTO_RE.search(title):
        return "how_to"
    if _NUMBER_LIST_RE.search(title):
        return "list_or_numbered"
    if _QUESTION_RE.search(title):
        return "question"
    return "statement"


def build_channel_audit(
    *,
    connection: dict[str, Any],
    videos: Sequence[dict[str, Any]],
    retention_curves: Sequence[dict[str, Any]],
    chunks_by_video: dict[str, list[dict[str, Any]]],
    requested_limit: int,
) -> ChannelAuditOut:
    """Compute cross-video distribution, title format patterns, and drop-offs."""
    epistemic_note = (
        "Observed patterns across your channel videos are descriptive correlations "
        "and testable hypotheses — they do not establish single-factor causation or "
        "guarantee future views, which also depend on CTR, topic demand, and traffic mix."
    )
    missing_data: list[str] = []

    if not videos:
        missing_data.extend(
            [
                "No synced videos found for this channel connection; run /sync first.",
                "Retention curves, impression CTR, traffic sources, and audience demographics are unavailable.",
            ]
        )
        return ChannelAuditOut(
            connection_id=str(connection["id"]),
            channel_id=str(connection["channel_id"]),
            channel_title=str(connection["channel_title"]),
            audited_video_count=0,
            requested_limit=requested_limit,
            distribution=ChannelAuditDistribution(
                video_count=0,
                median_views=0.0,
                q1_views=0.0,
                q3_views=0.0,
                iqr_views=0.0,
                median_engagement_rate=0.0,
                top_quartile_avg_views=0.0,
                bottom_quartile_avg_views=0.0,
                top_examples=[],
                bottom_examples=[],
            ),
            patterns=[],
            missing_data=missing_data,
            epistemic_note=epistemic_note,
        )

    audited_ids = {str(v["video_id"]) for v in videos}

    # Precompute citation tag lookup per video (earliest chunk or aligned drop-off)
    default_citation_by_video: dict[str, str] = {}
    for vid, c_list in chunks_by_video.items():
        if c_list:
            default_citation_by_video[vid] = format_timestamp_tag(
                int(c_list[0]["start_time"])
            )

    # ── 1. View & Engagement Distribution ─────────────────────────────────
    sorted_by_views = sorted(
        videos,
        key=lambda v: (-int(v.get("view_count") or 0), str(v["video_id"])),
    )
    views_asc = sorted(float(int(v.get("view_count") or 0)) for v in videos)
    eng_rates = [_engagement_rate(dict(v)) for v in videos]

    median_views = round(float(statistics.median(views_asc)), 1)
    q1_views = round(_percentile(views_asc, 0.25), 1)
    q3_views = round(_percentile(views_asc, 0.75), 1)
    iqr_views = round(q3_views - q1_views, 1)
    median_eng = round(float(statistics.median(eng_rates)), 2)

    q_size = max(1, len(sorted_by_views) // 4)
    top_q_videos = sorted_by_views[:q_size]
    bottom_q_videos = sorted_by_views[-q_size:]
    top_q_avg = round(
        sum(int(v.get("view_count") or 0) for v in top_q_videos) / len(top_q_videos),
        1,
    )
    bottom_q_avg = round(
        sum(int(v.get("view_count") or 0) for v in bottom_q_videos)
        / len(bottom_q_videos),
        1,
    )

    def _to_view_example(v: dict[str, Any]) -> ChannelAuditExample:
        vid = str(v["video_id"])
        return ChannelAuditExample(
            video_id=vid,
            title=str(v["title"]),
            metric_label="views",
            metric_value=float(int(v.get("view_count") or 0)),
            citation_tag=default_citation_by_video.get(vid),
        )

    top_examples = [_to_view_example(dict(v)) for v in sorted_by_views[:3]]
    bottom_examples = [
        _to_view_example(dict(v)) for v in list(reversed(sorted_by_views[-3:]))
    ]

    distribution = ChannelAuditDistribution(
        video_count=len(videos),
        median_views=median_views,
        q1_views=q1_views,
        q3_views=q3_views,
        iqr_views=iqr_views,
        median_engagement_rate=median_eng,
        top_quartile_avg_views=top_q_avg,
        bottom_quartile_avg_views=bottom_q_avg,
        top_examples=top_examples,
        bottom_examples=bottom_examples,
    )

    patterns: list[ChannelAuditPattern] = [
        ChannelAuditPattern(
            pattern_type="distribution",
            summary=(
                f"Across {len(videos)} audited videos, median views are {median_views:,.0f} "
                f"(IQR {q1_views:,.0f}–{q3_views:,.0f}), median engagement rate is {median_eng:.2f}%, "
                f"and top-quartile uploads average {top_q_avg:,.0f} views vs {bottom_q_avg:,.0f} in the bottom quartile."
            ),
            sample_size=len(videos),
            examples=top_examples[:2] + bottom_examples[:1],
        )
    ]

    # ── 2. Title Format Patterns ──────────────────────────────────────────
    by_format: dict[str, list[dict[str, Any]]] = {}
    for v in videos:
        fmt = _classify_title_format(str(v["title"]))
        by_format.setdefault(fmt, []).append(dict(v))

    format_summaries: list[str] = []
    format_examples: list[ChannelAuditExample] = []
    for fmt, group in sorted(
        by_format.items(),
        key=lambda item: (
            -statistics.median(int(v.get("view_count") or 0) for v in item[1]),
            -len(item[1]),
        ),
    ):
        fmt_median = statistics.median(int(v.get("view_count") or 0) for v in group)
        format_summaries.append(f"{fmt}: {len(group)} video(s), median {fmt_median:,.0f} views")
        best = max(group, key=lambda v: int(v.get("view_count") or 0))
        format_examples.append(_to_view_example(best))

    patterns.append(
        ChannelAuditPattern(
            pattern_type="title_format",
            summary=f"Observed title format breakdown — {'; '.join(format_summaries[:4])}.",
            sample_size=len(videos),
            examples=format_examples[:4],
        )
    )

    # ── 3. Recurring Retention Drop-Off Patterns ──────────────────────────
    title_by_vid = {str(v["video_id"]): str(v["title"]) for v in videos}
    matched_curves = [c for c in retention_curves if str(c["video_id"]) in audited_ids]
    early_drop_examples: list[ChannelAuditExample] = []
    late_drop_count = 0

    for curve in matched_curves:
        vid = str(curve["video_id"])
        pts = _parse_points_json(curve["points_json"])
        raw_drops = detect_drop_offs(pts, threshold_pct=3.0, max_results=3)
        aligned = align_drop_offs_with_chunks(raw_drops, chunks_by_video.get(vid, []))
        for drop in aligned:
            if drop.start_sec <= 30:
                early_drop_examples.append(
                    ChannelAuditExample(
                        video_id=vid,
                        title=title_by_vid.get(vid, vid),
                        metric_label="drop_pct",
                        metric_value=drop.drop_pct,
                        citation_tag=drop.citation_tag or format_timestamp_tag(drop.start_sec),
                    )
                )
            else:
                late_drop_count += 1

    if matched_curves:
        early_drop_examples.sort(key=lambda ex: -ex.metric_value)
        patterns.append(
            ChannelAuditPattern(
                pattern_type="retention_dropoff",
                summary=(
                    f"Across {len(matched_curves)} video(s) with retention curves, detected "
                    f"{len(early_drop_examples)} early drop-off(s) (<=30s) and {late_drop_count} mid/late drop-off(s)."
                ),
                sample_size=len(matched_curves),
                examples=early_drop_examples[:4],
            )
        )
    else:
        missing_data.append(
            "No owner retention curves matched the audited channel videos; drop-off recurrence could not be evaluated."
        )

    if len(videos) < MIN_AUDIT_LIMIT:
        missing_data.append(
            f"Only {len(videos)} video(s) available for this channel (<20 target); sample size is small so pattern estimates may shift as more uploads sync."
        )
    if not any(chunks_by_video.values()):
        missing_data.append(
            "No ingested transcript chunks found for the audited videos; spoken-hook citations are unavailable."
        )
    missing_data.append(
        "Impression CTR, thumbnail visual features, traffic sources, and audience demographics are not included in synced channel stats."
    )

    return ChannelAuditOut(
        connection_id=str(connection["id"]),
        channel_id=str(connection["channel_id"]),
        channel_title=str(connection["channel_title"]),
        audited_video_count=len(videos),
        requested_limit=requested_limit,
        distribution=distribution,
        patterns=patterns,
        missing_data=missing_data,
        epistemic_note=epistemic_note,
    )


async def _execute_channel_audit(
    connection_id: str,
    limit: int,
    request: Request,
    current_user: CurrentUser,
) -> ChannelAuditOut:
    valid_id = _validate_uuid(connection_id)
    effective_limit = _clamp_audit_limit(limit)
    pool = get_pool(request.app)

    conn_row = await pool.fetchrow(
        f"""
        SELECT {_CHANNEL_PUBLIC_COLUMNS}
        FROM connected_channels
        WHERE id = $1::uuid
        """,
        valid_id,
    )
    if not conn_row or conn_row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel connection not found",
        )

    video_rows = await pool.fetch(
        """
        SELECT video_id, title, view_count, like_count, comment_count, published_at
        FROM channel_videos
        WHERE connection_id = $1::uuid AND owner_id = $2
        ORDER BY published_at DESC NULLS LAST, fetched_at DESC
        LIMIT $3
        """,
        valid_id,
        current_user.id,
        effective_limit,
    )
    videos = [dict(r) for r in video_rows]
    audited_ids = [str(v["video_id"]) for v in videos]

    retention_curves = await _fetch_owned_retention_curves(pool, current_user.id)
    raw_chunks = await _fetch_chunks_for_owned_videos(pool, audited_ids)
    chunks_by_video: dict[str, list[dict[str, Any]]] = {}
    for ch in raw_chunks:
        chunks_by_video.setdefault(str(ch["video_id"]), []).append(ch)

    return build_channel_audit(
        connection=dict(conn_row),
        videos=videos,
        retention_curves=retention_curves,
        chunks_by_video=chunks_by_video,
        requested_limit=effective_limit,
    )


@router.post("/channels/{connection_id}/audit", response_model=ChannelAuditOut)
async def post_channel_audit(
    connection_id: str,
    request: Request,
    limit: int = Query(default=MAX_AUDIT_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ChannelAuditOut:
    """Audit 20–50 videos on the owner's connected channel and return example-backed patterns."""
    return await _execute_channel_audit(connection_id, limit, request, current_user)


@router.get("/channels/{connection_id}/audit", response_model=ChannelAuditOut)
async def get_channel_audit(
    connection_id: str,
    request: Request,
    limit: int = Query(default=MAX_AUDIT_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ChannelAuditOut:
    """Audit 20–50 videos on the owner's connected channel and return example-backed patterns."""
    return await _execute_channel_audit(connection_id, limit, request, current_user)
