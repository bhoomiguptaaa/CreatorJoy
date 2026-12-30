"""Owner-scoped competitor channel & topic watch routes (/api/watch)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.routes.retention import _normalize_video_id
from app.schemas import (
    WatchDigestGroup,
    WatchDigestOut,
    WatchSnapshotCreateRequest,
    WatchSnapshotOut,
    WatchTargetCreate,
    WatchTargetOut,
)

router = APIRouter()

WATCH_RETENTION_DAYS = 30
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_CHANNEL_TOKEN_RE = re.compile(r"^[A-Za-z0-9_@.-]{2,100}$")

_TARGET_COLUMNS = """
    id::text AS id,
    owner_id,
    kind,
    target_value,
    label,
    cadence,
    created_at
"""

_SNAPSHOT_COLUMNS = """
    id::text AS id,
    target_id::text AS target_id,
    video_id,
    title,
    published_at,
    metric_note,
    fetched_at,
    expires_at
"""


def _clean_text(raw: str) -> str:
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _validate_target_uuid(target_id: str) -> str:
    try:
        return str(uuid.UUID(target_id))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Watch target not found",
        ) from None


def normalize_watch_target(kind: str, raw_value: str) -> str:
    """Validate and normalize a YouTube channel ID/@handle or topic search string."""
    cleaned = _clean_text(raw_value)
    if not cleaned:
        raise HTTPException(status_code=422, detail="target_value must not be empty")

    if kind == "channel":
        lowered = cleaned.lower()
        if "youtube.com" in lowered or "youtu.be" in lowered:
            parsed = urlparse(cleaned if "://" in cleaned else f"https://{cleaned}")
            host = (parsed.hostname or "").lower()
            if not (
                host == "youtu.be"
                or host == "youtube.com"
                or host.endswith(".youtube.com")
            ):
                raise HTTPException(
                    status_code=422,
                    detail="Only YouTube channel URLs, handles, or IDs are supported",
                )
            parts = [p for p in parsed.path.split("/") if p]
            if parts and parts[0].startswith("@"):
                return parts[0].lower()
            if len(parts) >= 2 and parts[0] in {"channel", "c", "user"}:
                return parts[1]
            raise HTTPException(
                status_code=422,
                detail="Unrecognized YouTube channel URL format",
            )

        if not _CHANNEL_TOKEN_RE.match(cleaned):
            raise HTTPException(
                status_code=422,
                detail="Invalid YouTube channel handle or ID",
            )
        return cleaned.lower() if cleaned.startswith("@") else cleaned

    if len(cleaned) < 2 or len(cleaned) > 120:
        raise HTTPException(
            status_code=422,
            detail="Topic target_value must be between 2 and 120 characters",
        )
    return cleaned.lower()


def _row_to_target(row: Any) -> WatchTargetOut:
    return WatchTargetOut(
        id=str(row["id"]),
        owner_id=row["owner_id"],
        kind=row["kind"],
        target_value=row["target_value"],
        label=row["label"],
        cadence=row["cadence"],
        created_at=row["created_at"],
    )


def _row_to_snapshot(row: Any) -> WatchSnapshotOut:
    return WatchSnapshotOut(
        id=str(row["id"]),
        target_id=str(row["target_id"]),
        video_id=row["video_id"],
        title=row["title"],
        published_at=row["published_at"],
        metric_note=row["metric_note"],
        fetched_at=row["fetched_at"],
        expires_at=row["expires_at"],
    )


def build_weekly_digest(
    targets: Sequence[WatchTargetOut],
    snapshots: Sequence[WatchSnapshotOut],
    *,
    now: datetime | None = None,
) -> WatchDigestOut:
    """Build a deterministic weekly watch digest across owner targets and active snapshots."""
    generated_at = now or datetime.now(UTC)
    by_target: dict[str, list[WatchSnapshotOut]] = {}
    for snap in snapshots:
        if snap.expires_at <= generated_at:
            continue
        by_target.setdefault(snap.target_id, []).append(snap)

    groups: list[WatchDigestGroup] = []
    empty_labels: list[str] = []

    for target in targets:
        items = sorted(
            by_target.get(target.id, []),
            key=lambda s: (
                s.published_at or s.fetched_at,
                s.fetched_at,
            ),
            reverse=True,
        )
        if not items:
            empty_labels.append(target.label)
            summary = (
                f"No active snapshots captured in the current 30-day retention window "
                f"for {target.kind} watch '{target.label}'."
            )
        else:
            latest_title = items[0].title
            summary = (
                f"{len(items)} recent update(s) tracked for {target.kind} "
                f"'{target.label}', led by \"{latest_title}\"."
            )
        groups.append(
            WatchDigestGroup(
                target=target,
                snapshot_count=len(items),
                summary=summary,
                items=items,
            )
        )

    missing_data: list[str] = []
    if not targets:
        missing_data.append(
            "No competitor channels or topics watched yet; add a watch target to build your weekly digest."
        )
    elif empty_labels:
        missing_data.append(
            f"No non-expired snapshots stored yet for: {', '.join(empty_labels[:5])}."
        )
    missing_data.append(
        "External channel impression CTR, private retention curves, traffic sources, and viewer demographics are unavailable."
    )

    epistemic_note = (
        f"Weekly digest summarizes user-selected watch snapshots retained for up to "
        f"{WATCH_RETENTION_DAYS} days. External video activity is observational only — "
        "it does not establish single-factor causation or guarantee performance on your channel."
    )

    total_snapshots = sum(g.snapshot_count for g in groups)
    return WatchDigestOut(
        generated_at=generated_at,
        cadence="weekly",
        retention_days=WATCH_RETENTION_DAYS,
        target_count=len(targets),
        total_snapshots=total_snapshots,
        groups=groups,
        missing_data=missing_data,
        epistemic_note=epistemic_note,
    )


async def purge_expired_watch_snapshots(pool: Any) -> dict[str, int]:
    """Delete external watch snapshots past the 30-day retention ceiling."""
    deleted = await pool.fetch(
        """
        DELETE FROM watch_snapshots
        WHERE expires_at <= NOW()
        RETURNING id::text AS id
        """
    )
    return {"deleted_snapshots": len(deleted)}


@router.get("/watch/targets", response_model=list[WatchTargetOut])
async def list_watch_targets(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> list[WatchTargetOut]:
    """List watch targets owned by the authenticated user."""
    pool = get_pool(request.app)
    rows = await pool.fetch(
        f"""
        SELECT {_TARGET_COLUMNS}
        FROM watch_targets
        WHERE owner_id = $1
        ORDER BY created_at DESC
        """,
        current_user.id,
    )
    return [_row_to_target(r) for r in rows]


@router.post(
    "/watch/targets",
    response_model=WatchTargetOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_watch_target(
    body: WatchTargetCreate,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> WatchTargetOut:
    """Create or update an owner-scoped channel or topic watch target."""
    normalized_value = normalize_watch_target(body.kind, body.target_value)
    label = _clean_text(body.label or body.target_value)
    if not label:
        label = normalized_value
    label = label[:120]

    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        INSERT INTO watch_targets (owner_id, kind, target_value, label, cadence)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (owner_id, kind, target_value) DO UPDATE
        SET label = EXCLUDED.label,
            cadence = EXCLUDED.cadence
        RETURNING {_TARGET_COLUMNS}
        """,
        current_user.id,
        body.kind,
        normalized_value,
        label,
        body.cadence,
    )
    return _row_to_target(row)


@router.delete("/watch/targets/{target_id}")
async def delete_watch_target(
    target_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Hard-delete an owned watch target and its snapshots; return 404 otherwise."""
    valid_id = _validate_target_uuid(target_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        "SELECT id::text AS id, owner_id FROM watch_targets WHERE id = $1::uuid",
        valid_id,
    )
    if not row or row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Watch target not found",
        )

    await pool.execute(
        "DELETE FROM watch_snapshots WHERE target_id = $1::uuid AND owner_id = $2",
        valid_id,
        current_user.id,
    )
    await pool.execute(
        "DELETE FROM watch_targets WHERE id = $1::uuid AND owner_id = $2",
        valid_id,
        current_user.id,
    )
    return {"deleted": True, "id": valid_id}


@router.post(
    "/watch/snapshots",
    response_model=list[WatchSnapshotOut],
    status_code=status.HTTP_201_CREATED,
)
async def record_watch_snapshots(
    body: WatchSnapshotCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> list[WatchSnapshotOut]:
    """Record snapshots for an owned watch target with a strict 30-day expiry."""
    valid_target_id = _validate_target_uuid(body.target_id)
    pool = get_pool(request.app)
    target_row = await pool.fetchrow(
        "SELECT id::text AS id, owner_id FROM watch_targets WHERE id = $1::uuid",
        valid_target_id,
    )
    if not target_row or target_row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Watch target not found",
        )

    now = datetime.now(UTC)
    expires_at = now + timedelta(days=WATCH_RETENTION_DAYS)
    saved: list[WatchSnapshotOut] = []

    for item in body.items:
        clean_video_id = _normalize_video_id(item.video_id)
        clean_title = _clean_text(item.title)[:300]
        if not clean_title:
            raise HTTPException(status_code=422, detail="Snapshot title must not be empty")
        clean_note = _clean_text(item.metric_note)[:300]

        row = await pool.fetchrow(
            f"""
            INSERT INTO watch_snapshots (
                target_id, owner_id, title, video_id,
                published_at, metric_note, fetched_at, expires_at
            )
            VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8)
            RETURNING {_SNAPSHOT_COLUMNS}
            """,
            valid_target_id,
            current_user.id,
            clean_title,
            clean_video_id,
            item.published_at,
            clean_note,
            now,
            expires_at,
        )
        saved.append(_row_to_snapshot(row))

    return saved


@router.get("/watch/digest", response_model=WatchDigestOut)
async def get_weekly_digest(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> WatchDigestOut:
    """Build the authenticated owner's weekly digest from non-expired snapshots."""
    pool = get_pool(request.app)
    target_rows = await pool.fetch(
        f"""
        SELECT {_TARGET_COLUMNS}
        FROM watch_targets
        WHERE owner_id = $1
        ORDER BY created_at DESC
        """,
        current_user.id,
    )
    snapshot_rows = await pool.fetch(
        f"""
        SELECT {_SNAPSHOT_COLUMNS}
        FROM watch_snapshots
        WHERE owner_id = $1 AND expires_at > NOW()
        ORDER BY published_at DESC NULLS LAST, fetched_at DESC
        """,
        current_user.id,
    )

    targets = [_row_to_target(r) for r in target_rows]
    snapshots = [_row_to_snapshot(r) for r in snapshot_rows]
    return build_weekly_digest(targets, snapshots)
