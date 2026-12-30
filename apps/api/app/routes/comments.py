"""Owner-scoped video comment insights (/api/comments) with 30-day retention."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.routes.retention import _normalize_video_id
from app.schemas import (
    CommentInput,
    CommentInsightGroup,
    CommentInsightsOut,
    CommentsImportOut,
    CommentsImportRequest,
    CommentSourceItem,
)

router = APIRouter()

MAX_COMMENT_BATCH = 200
MAX_COMMENT_LENGTH = 2000
COMMENT_RETENTION_DAYS = 30

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")

_REQUEST_RE = re.compile(
    r"\b("
    r"can you make|could you make|can you do|could you do|could you cover|"
    r"can you cover|please make|please do|please cover|make a video|do a video|"
    r"do a tutorial|tutorial on|part\s*2|part\s*two|follow[\s-]*up|"
    r"next video|would love to see|cover next|review next|test the|compare this with"
    r")\b",
    re.IGNORECASE,
)

_QUESTION_STARTER_RE = re.compile(
    r"^\s*(?:what|which|how|why|where|when|who|does|did|is\s+there|are\s+you|"
    r"can\s+you\s+explain|link\s+to)\b",
    re.IGNORECASE,
)

_TOPIC_STOPWORDS = frozenset(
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
        "which",
        "how",
        "why",
        "where",
        "when",
        "who",
        "does",
        "did",
        "can",
        "could",
        "would",
        "please",
        "make",
        "video",
        "videos",
        "part",
        "next",
        "about",
        "just",
        "really",
        "great",
        "good",
        "love",
        "thanks",
        "thank",
        "tutorial",
        "cover",
        "using",
        "used",
        "one",
        "more",
        "some",
    }
)


def sanitize_comment_text(raw: str) -> str:
    """Treat raw comment text strictly as untrusted data: strip control chars & cap length."""
    cleaned = _CONTROL_CHARS_RE.sub("", raw)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        raise HTTPException(
            status_code=422,
            detail="Comment text must not be empty",
        )
    if len(cleaned) > MAX_COMMENT_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"Comment text exceeds maximum length of {MAX_COMMENT_LENGTH} characters",
        )
    return cleaned


def sanitize_author_label(raw: str | None) -> str | None:
    """Store only anonymized/optional display labels (never emails or control chars)."""
    if raw is None:
        return None
    cleaned = _CONTROL_CHARS_RE.sub("", raw)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return None
    if _EMAIL_RE.match(cleaned):
        return "Viewer"
    return cleaned[:64]


def _normalize_import_batch(body: CommentsImportRequest) -> list[dict[str, Any]]:
    items: list[CommentInput] = []
    if body.comments is not None:
        items = list(body.comments)
    elif body.raw_text is not None:
        lines = [ln.strip() for ln in body.raw_text.splitlines() if ln.strip()]
        items = [CommentInput(text=ln) for ln in lines]
    else:
        raise HTTPException(
            status_code=422,
            detail="Provide either comments or raw_text",
        )

    if not items:
        raise HTTPException(
            status_code=422,
            detail="Import payload must contain at least 1 comment",
        )
    if len(items) > MAX_COMMENT_BATCH:
        raise HTTPException(
            status_code=422,
            detail=f"Comment import batch exceeds maximum of {MAX_COMMENT_BATCH} comments",
        )

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(items, start=1):
        clean_text = sanitize_comment_text(item.text)
        clean_author = sanitize_author_label(item.author_label)
        raw_cid = (item.comment_id or "").strip()
        if raw_cid:
            cid = _CONTROL_CHARS_RE.sub("", raw_cid)[:128]
        else:
            digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:12]
            cid = f"c_{digest}"
        if cid in seen_ids:
            cid = f"{cid}_{idx}"
        seen_ids.add(cid)

        normalized.append(
            {
                "comment_id": cid,
                "author_label": clean_author,
                "text": clean_text,
                "like_count": max(0, int(item.like_count)),
                "published_at": item.published_at,
            }
        )
    return normalized


def _classify_comment(text: str) -> Literal["question", "request", "praise_or_feedback"]:
    if _REQUEST_RE.search(text):
        return "request"
    if "?" in text or _QUESTION_STARTER_RE.search(text):
        return "question"
    return "praise_or_feedback"


def _topic_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if tok not in _TOPIC_STOPWORDS and len(tok) >= 3
    }


def _group_bucket(
    items: Sequence[CommentSourceItem],
    fallback_label: str,
) -> list[CommentInsightGroup]:
    """Cluster comments sharing keywords while keeping every source comment visible."""
    if not items:
        return []

    sorted_items = sorted(
        items, key=lambda c: (-c.like_count, c.comment_id)
    )
    clusters: list[dict[str, Any]] = []

    for item in sorted_items:
        tokens = _topic_tokens(item.text)
        best_idx: int | None = None
        best_overlap = 0

        for idx, cluster in enumerate(clusters):
            overlap = len(tokens & cluster["tokens"])
            if overlap > best_overlap:
                best_overlap = overlap
                best_idx = idx

        if best_idx is not None and best_overlap >= 1:
            clusters[best_idx]["items"].append(item)
            clusters[best_idx]["tokens"].update(tokens)
            clusters[best_idx]["counts"].update(tokens)
        else:
            clusters.append(
                {
                    "items": [item],
                    "tokens": set(tokens),
                    "counts": Counter(tokens),
                }
            )

    groups: list[CommentInsightGroup] = []
    for cluster in clusters:
        top_terms = [term for term, _ in cluster["counts"].most_common(2)]
        topic = " / ".join(t.capitalize() for t in top_terms) if top_terms else fallback_label
        cluster_items = sorted(
            cluster["items"], key=lambda c: (-c.like_count, c.comment_id)
        )
        groups.append(
            CommentInsightGroup(
                topic=topic,
                count=len(cluster_items),
                comments=cluster_items,
            )
        )

    groups.sort(
        key=lambda g: (
            -g.count,
            -max(c.like_count for c in g.comments),
            g.topic,
        )
    )
    return groups


def build_comment_insights(
    video_id: str,
    rows: Sequence[dict[str, Any]],
) -> CommentInsightsOut:
    """Group owner-scoped comments into questions, requests, and general feedback."""
    questions_raw: list[CommentSourceItem] = []
    requests_raw: list[CommentSourceItem] = []
    feedback_raw: list[CommentSourceItem] = []
    latest_expiry: datetime | None = None

    for r in rows:
        exp = r.get("expires_at")
        if isinstance(exp, datetime) and (latest_expiry is None or exp > latest_expiry):
            latest_expiry = exp

        source_item = CommentSourceItem(
            comment_id=str(r["comment_id"]),
            author_label=r.get("author_label"),
            text=str(r["text"]),
            like_count=int(r.get("like_count") or 0),
            published_at=r.get("published_at"),
        )
        bucket = _classify_comment(source_item.text)
        if bucket == "question":
            questions_raw.append(source_item)
        elif bucket == "request":
            requests_raw.append(source_item)
        else:
            feedback_raw.append(source_item)

    return CommentInsightsOut(
        video_id=video_id,
        total_comments=len(rows),
        questions=_group_bucket(questions_raw, "General Questions"),
        requests=_group_bucket(requests_raw, "Topic Requests"),
        praise_or_feedback=_group_bucket(feedback_raw, "General Feedback"),
        expires_at=latest_expiry,
        retention_note=(
            f"Comments are scoped to your account and auto-expire after "
            f"{COMMENT_RETENTION_DAYS} days (or on delete)."
        ),
    )


async def purge_expired_comments(pool: Any) -> dict[str, int]:
    """Delete video_comments rows past their 30-day retention window."""
    deleted = await pool.fetch(
        """
        DELETE FROM video_comments
        WHERE expires_at <= NOW()
        RETURNING id::text AS id
        """
    )
    return {"deleted_comments": len(deleted)}


@router.post("/comments/import", response_model=CommentsImportOut)
async def import_comments(
    body: CommentsImportRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> CommentsImportOut:
    """Import sanitized owner-scoped comments with a 30-day expiry and group them."""
    video_id = _normalize_video_id(body.video_id)
    batch = _normalize_import_batch(body)
    expires_at = datetime.now(UTC) + timedelta(days=COMMENT_RETENTION_DAYS)

    pool = get_pool(request.app)
    for item in batch:
        await pool.execute(
            """
            INSERT INTO video_comments (
                owner_id, video_id, comment_id, author_label,
                text, like_count, published_at, expires_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (owner_id, video_id, comment_id) DO UPDATE
            SET author_label = EXCLUDED.author_label,
                text = EXCLUDED.text,
                like_count = EXCLUDED.like_count,
                published_at = EXCLUDED.published_at,
                expires_at = EXCLUDED.expires_at
            """,
            current_user.id,
            video_id,
            item["comment_id"],
            item["author_label"],
            item["text"],
            item["like_count"],
            item["published_at"],
            expires_at,
        )

    rows = await pool.fetch(
        """
        SELECT comment_id, author_label, text, like_count, published_at, expires_at
        FROM video_comments
        WHERE owner_id = $1 AND video_id = $2 AND expires_at > NOW()
        ORDER BY like_count DESC, created_at DESC
        """,
        current_user.id,
        video_id,
    )
    insights = build_comment_insights(video_id, [dict(r) for r in rows])
    return CommentsImportOut(
        video_id=video_id,
        imported_count=len(batch),
        expires_at=expires_at,
        insights=insights,
    )


@router.get("/comments/{video_id}/insights", response_model=CommentInsightsOut)
async def get_comment_insights(
    video_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> CommentInsightsOut:
    """Return grouped questions/requests + source comments owned by current_user."""
    clean_video_id = _normalize_video_id(video_id)
    pool = get_pool(request.app)
    rows = await pool.fetch(
        """
        SELECT comment_id, author_label, text, like_count, published_at, expires_at
        FROM video_comments
        WHERE owner_id = $1 AND video_id = $2 AND expires_at > NOW()
        ORDER BY like_count DESC, created_at DESC
        """,
        current_user.id,
        clean_video_id,
    )
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No comments found for this video",
        )
    return build_comment_insights(clean_video_id, [dict(r) for r in rows])


@router.delete("/comments/{video_id}")
async def delete_comments(
    video_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Hard-delete all stored comments owned by current_user for video_id."""
    clean_video_id = _normalize_video_id(video_id)
    pool = get_pool(request.app)
    deleted_rows = await pool.fetch(
        """
        DELETE FROM video_comments
        WHERE owner_id = $1 AND video_id = $2
        RETURNING id::text AS id
        """,
        current_user.id,
        clean_video_id,
    )
    if not deleted_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No comments found for this video",
        )
    return {
        "deleted": True,
        "video_id": clean_video_id,
        "deleted_count": len(deleted_rows),
    }
