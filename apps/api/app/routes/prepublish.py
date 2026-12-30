"""Owner-scoped pre-publish script and title checker (/api/prepublish/check)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Depends, Request

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.routes.retention import (
    _parse_points_json,
    align_drop_offs_with_chunks,
    detect_drop_offs,
    format_timestamp_tag,
)
from app.schemas import (
    MatchedPriorVideo,
    PrepublishCheckOut,
    PrepublishCheckRequest,
    RetentionDropOff,
)

router = APIRouter()

_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "your",
        "you",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "what",
        "when",
        "why",
        "how",
        "all",
        "any",
        "can",
        "will",
        "just",
        "into",
        "about",
        "video",
        "videos",
        "today",
        "here",
        "there",
        "they",
        "them",
        "their",
        "then",
        "than",
    }
)

_PREAMBLE_PATTERNS = (
    "hey guys",
    "welcome back",
    "in today's video",
    "in this video",
    "before we start",
    "before jumping in",
    "make sure to subscribe",
    "don't forget to like",
    "long story short",
)

_PROMISSORY_RE = re.compile(
    r"\b(guaranteed|100%\s+works?|always\s+works?|never\s+fails?|zero\s+risk|instant\s+results?)\b",
    re.IGNORECASE,
)


def _content_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if tok not in _STOPWORDS and len(tok) >= 3
    }


def _opening_words(script: str, count: int) -> str:
    words = script.strip().split()
    return " ".join(words[:count])


def _safe_excerpt(text: str, cap: int = 120) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= cap:
        return cleaned
    return f"{cleaned[: cap - 3].rstrip()}..."


async def _fetch_owned_channel_videos(
    pool: Any,
    owner_id: str,
    channel_id: str | None,
) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        SELECT cv.video_id,
               cv.title,
               cv.view_count,
               cv.like_count,
               cv.comment_count,
               cv.published_at,
               cc.channel_id
        FROM channel_videos cv
        JOIN connected_channels cc ON cc.id = cv.connection_id
        WHERE cv.owner_id = $1
          AND cc.owner_id = $1
          AND ($2::text IS NULL OR cc.channel_id = $2)
        ORDER BY cv.published_at DESC NULLS LAST, cv.fetched_at DESC
        LIMIT 25
        """,
        owner_id,
        channel_id.strip() if channel_id else None,
    )
    return [dict(r) for r in rows]


async def _fetch_owned_retention_curves(
    pool: Any,
    owner_id: str,
) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        SELECT video_id, source, duration_seconds, points_json
        FROM retention_curves
        WHERE owner_id = $1
        ORDER BY updated_at DESC
        LIMIT 25
        """,
        owner_id,
    )
    return [dict(r) for r in rows]


async def _fetch_chunks_for_owned_videos(
    pool: Any,
    video_ids: Sequence[str],
) -> list[dict[str, Any]]:
    if not video_ids:
        return []
    rows = await pool.fetch(
        """
        SELECT chunk_id::text AS chunk_id,
               video_id,
               text,
               start_time::float AS start_time,
               end_time::float AS end_time,
               chunk_type
        FROM chunks
        WHERE video_id = ANY($1::text[])
        ORDER BY video_id ASC, start_time ASC
        """,
        list(video_ids),
    )
    return [dict(r) for r in rows]


def _analyze_prepublish(
    *,
    title: str,
    script: str,
    goal: str,
    channel_videos: Sequence[dict[str, Any]],
    retention_curves: Sequence[dict[str, Any]],
    chunks_by_video: dict[str, list[dict[str, Any]]],
    requested_video_ids: set[str] | None,
) -> PrepublishCheckOut:
    clean_title = " ".join(title.split())
    clean_script = script.strip()
    title_tokens = _content_tokens(clean_title)
    script_tokens = _content_tokens(clean_script)
    draft_tokens = title_tokens | script_tokens

    # Filter owned curves if specific video_ids were requested (still owner-scoped)
    curves_filtered = [
        c
        for c in retention_curves
        if requested_video_ids is None or c["video_id"] in requested_video_ids
    ]
    videos_filtered = [
        v
        for v in channel_videos
        if requested_video_ids is None or v["video_id"] in requested_video_ids
    ]

    dropoffs_by_video: dict[str, list[RetentionDropOff]] = {}
    for curve in curves_filtered:
        vid = str(curve["video_id"])
        pts = _parse_points_json(curve["points_json"])
        raw_drops = detect_drop_offs(pts, threshold_pct=3.0, max_results=5)
        aligned = align_drop_offs_with_chunks(
            raw_drops, chunks_by_video.get(vid, [])
        )
        dropoffs_by_video[vid] = aligned

    # Build unified prior video index strictly from creator-owned videos/curves
    prior_map: dict[str, dict[str, Any]] = {}
    for v in videos_filtered:
        vid = str(v["video_id"])
        prior_map[vid] = {
            "video_id": vid,
            "title": str(v.get("title") or vid),
            "view_count": int(v.get("view_count") or 0),
            "like_count": int(v.get("like_count") or 0),
            "comment_count": int(v.get("comment_count") or 0),
        }
    for curve in curves_filtered:
        vid = str(curve["video_id"])
        if vid not in prior_map:
            prior_map[vid] = {
                "video_id": vid,
                "title": f"Video {vid}",
                "view_count": None,
                "like_count": None,
                "comment_count": None,
            }

    # Score prior videos by lexical overlap + available retention/transcript evidence
    scored_priors: list[tuple[int, int, str, dict[str, Any]]] = []
    for vid, info in prior_map.items():
        vid_chunks = chunks_by_video.get(vid, [])
        vid_drops = dropoffs_by_video.get(vid, [])
        chunk_text = " ".join(str(c.get("text") or "") for c in vid_chunks)
        prior_tokens = _content_tokens(f"{info['title']} {chunk_text}")
        overlap = sorted(draft_tokens & prior_tokens)
        evidence_score = (2 if vid_drops else 0) + (1 if vid_chunks else 0)
        scored_priors.append(
            (len(overlap), evidence_score, vid, {**info, "overlap": overlap})
        )

    scored_priors.sort(key=lambda item: (-item[0], -item[1], item[2]))

    matched_prior_videos: list[MatchedPriorVideo] = []
    for _, _, vid, info in scored_priors[:5]:
        vid_chunks = chunks_by_video.get(vid, [])
        vid_drops = dropoffs_by_video.get(vid, [])
        overlap_words: list[str] = info["overlap"]

        reasons: list[str] = []
        citation_tag: str | None = None

        if overlap_words:
            reasons.append(
                f"shares topic terms ({', '.join(overlap_words[:4])}) with your draft"
            )
        else:
            reasons.append("recent creator baseline video")

        if info["view_count"] is not None:
            reasons.append(f"{info['view_count']:,} views")

        if vid_drops:
            top_drop = vid_drops[0]
            drop_msg = (
                f"prior retention drop of -{top_drop.drop_pct:.1f}% "
                f"at {top_drop.start_sec}s–{top_drop.end_sec}s"
            )
            if top_drop.transcript_excerpt:
                drop_msg += f' ("{_safe_excerpt(top_drop.transcript_excerpt, 80)}")'
            reasons.append(drop_msg)
            citation_tag = top_drop.citation_tag
        elif vid_chunks:
            first_chunk = vid_chunks[0]
            citation_tag = format_timestamp_tag(int(first_chunk["start_time"]))
            reasons.append(
                f'opening chunk {citation_tag} ("{_safe_excerpt(str(first_chunk.get("text") or ""), 80)}")'
            )

        matched_prior_videos.append(
            MatchedPriorVideo(
                video_id=vid,
                title=info["title"],
                reason="; ".join(reasons),
                citation_tag=citation_tag,
            )
        )

    # ── Title Notes ───────────────────────────────────────────────────────
    title_notes: list[str] = []
    t_len = len(clean_title)
    if t_len < 20:
        title_notes.append(
            f"Title length is {t_len} chars — very brief; adding concrete topic context may clarify viewer expectations."
        )
    elif t_len <= 65:
        title_notes.append(
            f"Title length is {t_len} chars, which fits within typical desktop and mobile display widths without heavy truncation."
        )
    else:
        title_notes.append(
            f"Title length is {t_len} chars (>65 chars) — key payoff words near the end risk truncating on mobile browse feeds."
        )

    if clean_title.isupper() and t_len >= 8:
        title_notes.append(
            "All-caps phrasing can look spammy to some audiences; mixed case with targeted emphasis is easier to scan."
        )

    title_matches = [
        p
        for p in scored_priors
        if p[3]["overlap"] and (title_tokens & _content_tokens(p[3]["title"]))
    ]
    if title_matches:
        top_title_match = title_matches[0][3]
        shared_title = sorted(title_tokens & _content_tokens(top_title_match["title"]))
        title_notes.append(
            f"Title overlaps with your earlier upload \"{top_title_match['title']}\" "
            f"on ({', '.join(shared_title[:4])}); making the new angle distinct may help repeat viewers differentiate it."
        )
    elif prior_map:
        title_notes.append(
            f"Title introduces a fresh topic framing compared to the {len(prior_map)} prior creator video(s) inspected."
        )

    # ── Hook & Opening Feedback ───────────────────────────────────────────
    hook_feedback: list[str] = []
    opening_15s = _opening_words(clean_script, 45)
    opening_5s = _opening_words(clean_script, 15)
    opening_lower = opening_15s.lower()
    opening_tokens = _content_tokens(opening_15s)

    matched_preambles = [p for p in _PREAMBLE_PATTERNS if p in opening_lower]
    if matched_preambles:
        hook_feedback.append(
            f"Opening (~first 15s) starts with preamble ({', '.join(matched_preambles[:2])}); "
            "moving the core tension or premise into the first 5 seconds is a strong hypothesis to test against early drop-off."
        )
    else:
        hook_feedback.append(
            f"Opening 5s snippet (\"{_safe_excerpt(opening_5s, 90)}\") avoids common channel throat-clearing phrases."
        )

    title_opening_overlap = sorted(title_tokens & opening_tokens)
    if title_tokens and not title_opening_overlap:
        hook_feedback.append(
            "Opening ~15s shares little vocabulary with the title; explicitly confirming the title's premise early may reduce bounce risk."
        )
    elif title_opening_overlap:
        hook_feedback.append(
            f"Opening ~15s reinforces key title terms ({', '.join(title_opening_overlap[:4])}), aligning expectation with delivery."
        )

    # Link hook feedback to prior drop-offs when available
    early_prior_drops: list[tuple[str, str, RetentionDropOff]] = []
    for vid, drops in dropoffs_by_video.items():
        for drop in drops:
            if drop.start_sec <= 30:
                early_prior_drops.append((vid, prior_map[vid]["title"], drop))

    if early_prior_drops:
        _, p_title, p_drop = max(early_prior_drops, key=lambda x: x[2].drop_pct)
        ref = p_drop.citation_tag or f"[{format_timestamp_tag(p_drop.start_sec)[1:-1]}]"
        detail = (
            f' around "{_safe_excerpt(p_drop.transcript_excerpt, 90)}"'
            if p_drop.transcript_excerpt
            else ""
        )
        hook_feedback.append(
            f'Your earlier video "{p_title}" experienced a -{p_drop.drop_pct:.1f}% drop at '
            f"{p_drop.start_sec}s–{p_drop.end_sec}s {ref}{detail}; tightening transitions before {p_drop.end_sec}s may help hold viewers (hypothesis)."
        )

    if goal == "hook":
        hook_feedback.append(
            "Hook focus: verify your first sentence creates an open loop or concrete stakes before any setup explanation."
        )
    elif goal == "clarity":
        sentences = [s.strip() for s in re.split(r"[.!?]+", clean_script) if s.strip()]
        long_sentences = [s for s in sentences if len(s.split()) > 32]
        if long_sentences:
            hook_feedback.append(
                f"Clarity focus: detected {len(long_sentences)} sentence(s) over 32 words; breaking them into shorter spoken beats may improve comprehension."
            )
        else:
            hook_feedback.append(
                "Clarity focus: sentence lengths stay concise for spoken delivery."
            )
    else:
        word_count = len(clean_script.split())
        est_minutes = max(0.1, round(word_count / 150.0, 1))
        hook_feedback.append(
            f"Retention pacing focus: draft is ~{word_count} words (~{est_minutes} min at ~150 wpm); check that each 20–30s beat introduces a fresh visual or narrative turn."
        )

    # ── Risk Flags ────────────────────────────────────────────────────────
    risk_flags: list[str] = []
    if matched_preambles:
        risk_flags.append(
            "Intro preamble risk: generic greeting or subscribe prompt appears in the opening ~15s."
        )
    if title_tokens and not title_opening_overlap:
        risk_flags.append(
            "Title-to-opening disconnect: opening ~15s does not echo the main topic terms from the title."
        )
    if early_prior_drops and any(
        kw in opening_lower for kw in ("sponsor", "today", "before", "setup", "intro")
    ):
        risk_flags.append(
            "Repeated early-drop pattern: your prior retention curves showed steep <=30s drop-offs alongside setup/preamble wording."
        )
    promissory_hits = _PROMISSORY_RE.findall(f"{clean_title} {clean_script}")
    if promissory_hits:
        risk_flags.append(
            f"Overclaiming / credibility risk: script or title uses absolute phrasing ({promissory_hits[0]}); consider qualifying claims with evidence."
        )

    # ── Missing Data Disclosures (F3) ─────────────────────────────────────
    missing_data: list[str] = []
    if not videos_filtered:
        missing_data.append(
            "No connected YouTube channel videos found for your account; historical title overlap and view baselines could not be evaluated."
        )
    if not curves_filtered:
        missing_data.append(
            "No owner retention curves found; script risks cannot yet be linked to measured viewer drop-off timestamps."
        )
    if not any(chunks_by_video.values()):
        missing_data.append(
            "No ingested transcript chunks found for your prior videos; matching relied on video titles and retention timestamps without spoken quotes."
        )
    missing_data.append(
        "Pre-publish thumbnail contrast, impression CTR, traffic source mix, and audience demographics are unavailable prior to upload."
    )

    epistemic_note = (
        "These notes are testable editorial hypotheses grounded only in your draft and "
        "available account history. Title and script changes alone do not guarantee views "
        "or retention outcomes, which also depend on thumbnail/CTR, topic demand, and traffic sources."
    )

    return PrepublishCheckOut(
        goal=goal,  # type: ignore[arg-type]
        title_notes=title_notes,
        hook_feedback=hook_feedback,
        matched_prior_videos=matched_prior_videos,
        risk_flags=risk_flags,
        missing_data=missing_data,
        epistemic_note=epistemic_note,
    )


@router.post("/prepublish/check", response_model=PrepublishCheckOut)
async def check_prepublish(
    body: PrepublishCheckRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> PrepublishCheckOut:
    """Analyze a draft title and script against the owner's prior videos & retention."""
    pool = get_pool(request.app)

    channel_videos = await _fetch_owned_channel_videos(
        pool, current_user.id, body.channel_id
    )
    retention_curves = await _fetch_owned_retention_curves(pool, current_user.id)

    requested_ids: set[str] | None = None
    if body.video_ids:
        requested_ids = {v.strip() for v in body.video_ids if v.strip()}

    owned_video_ids = {
        str(v["video_id"]) for v in channel_videos
    } | {str(c["video_id"]) for c in retention_curves}

    scoped_video_ids = (
        sorted(owned_video_ids & requested_ids)
        if requested_ids is not None
        else sorted(owned_video_ids)
    )

    raw_chunks = await _fetch_chunks_for_owned_videos(pool, scoped_video_ids)
    chunks_by_video: dict[str, list[dict[str, Any]]] = {}
    for chunk in raw_chunks:
        vid = str(chunk["video_id"])
        chunks_by_video.setdefault(vid, []).append(chunk)

    return _analyze_prepublish(
        title=body.title,
        script=body.script,
        goal=body.goal,
        channel_videos=channel_videos,
        retention_curves=retention_curves,
        chunks_by_video=chunks_by_video,
        requested_video_ids=requested_ids,
    )
