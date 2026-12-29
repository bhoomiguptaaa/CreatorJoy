"""Owner-scoped YouTube channel OAuth & retention routes (/api/channels)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.auth import CurrentUser, get_current_user
from app.channel_crypto import ChannelCryptoError, decrypt_token, encrypt_token
from app.config import settings
from app.db import get_pool
from app.schemas import (
    ChannelAuthorizeOut,
    ChannelCallbackRequest,
    ChannelConnectionOut,
    ChannelSyncOut,
    ChannelVideoOut,
)

logger = logging.getLogger(__name__)

router = APIRouter()

YOUTUBE_READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
GOOGLE_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_OAUTH_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
YOUTUBE_DATA_API_BASE = "https://www.googleapis.com/youtube/v3"

_CHANNEL_PUBLIC_COLUMNS = """
    id::text AS id,
    owner_id,
    provider,
    channel_id,
    channel_title,
    scopes,
    stats_fetched_at,
    expires_at,
    created_at,
    updated_at
"""

_CHANNEL_VIDEO_COLUMNS = """
    id::text AS id,
    connection_id::text AS connection_id,
    video_id,
    title,
    view_count,
    like_count,
    comment_count,
    published_at,
    fetched_at,
    expires_at
"""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _get_state_secret() -> bytes:
    raw = (
        settings.channel_oauth_state_secret
        or settings.channel_token_key
        or settings.auth_jwt_secret
        or ""
    ).strip()
    if not raw:
        if settings.allow_dev_auth_header:
            raw = "creatorjoy-dev-oauth-state-secret"
        else:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Channel OAuth state signing is not configured",
            )
    return hashlib.sha256(raw.encode("utf-8")).digest()


def sign_oauth_state(owner_id: str, ttl_seconds: int = 600) -> str:
    """Create an HMAC-SHA256 signed OAuth state bound to owner_id."""
    payload = {
        "owner_id": owner_id,
        "provider": "youtube",
        "nonce": secrets.token_urlsafe(16),
        "exp": int(time.time()) + ttl_seconds,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    payload_b64 = _b64url_encode(payload_bytes)
    sig = hmac.new(
        _get_state_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_oauth_state(state: str, expected_owner_id: str) -> dict[str, Any]:
    """Verify HMAC signature, expiry, provider, and owner binding on OAuth state."""
    parts = state.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OAuth state format",
        )

    payload_b64, sig_b64 = parts
    try:
        actual_sig = _b64url_decode(sig_b64)
        payload = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed OAuth state",
        ) from exc

    expected_sig = hmac.new(
        _get_state_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OAuth state signature",
        )

    if not isinstance(payload, dict) or payload.get("provider") != "youtube":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OAuth state provider",
        )

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or time.time() >= float(exp):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state expired",
        )

    if payload.get("owner_id") != expected_owner_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state does not belong to current user",
        )

    return payload


def _validate_uuid(connection_id: str) -> str:
    try:
        return str(uuid.UUID(connection_id))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel connection not found",
        ) from None


def _parse_scopes(raw_scopes: Any) -> list[str]:
    if isinstance(raw_scopes, list):
        return [str(s).strip() for s in raw_scopes if str(s).strip()]
    return [s for s in str(raw_scopes or "").split() if s]


def _row_to_connection(row: Any) -> ChannelConnectionOut:
    return ChannelConnectionOut(
        id=str(row["id"]),
        owner_id=row["owner_id"],
        provider=row["provider"],
        channel_id=row["channel_id"],
        channel_title=row["channel_title"],
        scopes=_parse_scopes(row["scopes"]),
        stats_fetched_at=row["stats_fetched_at"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_video(row: Any) -> ChannelVideoOut:
    return ChannelVideoOut(
        id=str(row["id"]),
        connection_id=str(row["connection_id"]),
        video_id=row["video_id"],
        title=row["title"],
        view_count=int(row["view_count"] or 0),
        like_count=int(row["like_count"] or 0),
        comment_count=int(row["comment_count"] or 0),
        published_at=row["published_at"],
        fetched_at=row["fetched_at"],
        expires_at=row["expires_at"],
    )


def _require_oauth_client_config() -> tuple[str, str, str]:
    client_id = (settings.google_oauth_client_id or "").strip()
    client_secret = (settings.google_oauth_client_secret or "").strip()
    redirect_uri = (settings.google_oauth_redirect_uri or "").strip()
    if not client_id or not client_secret or not redirect_uri:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured",
        )
    return client_id, client_secret, redirect_uri


async def exchange_youtube_code(code: str) -> dict[str, Any]:
    """Exchange Google OAuth authorization code for tokens."""
    client_id, client_secret, redirect_uri = _require_oauth_client_config()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_OAUTH_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to exchange YouTube OAuth authorization code",
        )
    return resp.json()


async def refresh_youtube_access_token(refresh_token: str) -> str:
    """Refresh an OAuth access token using a decrypted refresh token."""
    client_id, client_secret, _ = _require_oauth_client_config()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_OAUTH_TOKEN_URL,
            data={
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
            },
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to refresh YouTube OAuth token",
        )
    access_token = str(resp.json().get("access_token") or "").strip()
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="OAuth token refresh did not return an access token",
        )
    return access_token


async def fetch_own_youtube_channel(access_token: str) -> dict[str, Any]:
    """Fetch the authenticated user's own YouTube channel metadata."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{YOUTUBE_DATA_API_BASE}/channels",
            params={"part": "snippet,statistics", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to fetch YouTube channel profile",
        )
    items = resp.json().get("items") or []
    if not items:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No YouTube channel found for the authorized Google account",
        )
    item = items[0]
    snippet = item.get("snippet") or {}
    return {
        "channel_id": str(item.get("id") or "").strip(),
        "channel_title": str(snippet.get("title") or "Untitled Channel").strip(),
    }


async def fetch_own_channel_videos(
    access_token: str,
    channel_id: str,
    max_results: int = 10,
) -> list[dict[str, Any]]:
    """Fetch recent videos and statistics for the authenticated creator's channel."""
    headers = {"Authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        search_resp = await client.get(
            f"{YOUTUBE_DATA_API_BASE}/search",
            params={
                "part": "id",
                "forMine": "true",
                "type": "video",
                "order": "date",
                "maxResults": str(max_results),
            },
            headers=headers,
        )
        if search_resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to fetch channel videos from YouTube",
            )
        video_ids = [
            str(it.get("id", {}).get("videoId") or "").strip()
            for it in (search_resp.json().get("items") or [])
        ]
        video_ids = [vid for vid in video_ids if vid]
        if not video_ids:
            return []

        stats_resp = await client.get(
            f"{YOUTUBE_DATA_API_BASE}/videos",
            params={"part": "snippet,statistics", "id": ",".join(video_ids)},
            headers=headers,
        )
        if stats_resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to fetch channel video statistics from YouTube",
            )

    out: list[dict[str, Any]] = []
    for item in stats_resp.json().get("items") or []:
        snippet = item.get("snippet") or {}
        if snippet.get("channelId") and snippet.get("channelId") != channel_id:
            continue
        stats = item.get("statistics") or {}
        published_raw = snippet.get("publishedAt")
        published_at = None
        if published_raw:
            try:
                published_at = datetime.fromisoformat(
                    str(published_raw).replace("Z", "+00:00")
                )
            except ValueError:
                published_at = None
        out.append(
            {
                "video_id": str(item.get("id") or "").strip(),
                "title": str(snippet.get("title") or "Untitled Video").strip(),
                "view_count": int(stats.get("viewCount") or 0),
                "like_count": int(stats.get("likeCount") or 0),
                "comment_count": int(stats.get("commentCount") or 0),
                "published_at": published_at,
            }
        )
    return out


async def revoke_youtube_token(token: str) -> bool:
    """Best-effort Google OAuth token revocation hook (never logs raw token)."""
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                GOOGLE_OAUTH_REVOKE_URL,
                data={"token": token},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        return resp.status_code < 400
    except Exception:
        logger.warning("Best-effort OAuth token revocation failed")
        return False


async def purge_expired_channel_stats(pool: Any) -> dict[str, int]:
    """Delete expired channel_videos rows and clear expired stats timestamps (30-day policy)."""
    deleted_video_rows = await pool.fetch(
        """
        DELETE FROM channel_videos
        WHERE expires_at <= NOW()
        RETURNING id::text AS id
        """
    )
    cleared_channel_rows = await pool.fetch(
        """
        UPDATE connected_channels
        SET stats_fetched_at = NULL,
            expires_at = NULL,
            updated_at = NOW()
        WHERE expires_at IS NOT NULL AND expires_at <= NOW()
        RETURNING id::text AS id
        """
    )
    return {
        "deleted_videos": len(deleted_video_rows),
        "cleared_channels": len(cleared_channel_rows),
    }


@router.get("/channels/youtube/authorize", response_model=ChannelAuthorizeOut)
async def authorize_youtube_channel(
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ChannelAuthorizeOut:
    """Generate a Google OAuth consent URL with HMAC-signed owner-bound state."""
    client_id = (settings.google_oauth_client_id or "").strip()
    redirect_uri = (settings.google_oauth_redirect_uri or "").strip()
    if not client_id or not redirect_uri:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured",
        )

    state = sign_oauth_state(current_user.id)
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": YOUTUBE_READONLY_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return ChannelAuthorizeOut(
        authorize_url=f"{GOOGLE_OAUTH_AUTH_URL}?{query}",
        state=state,
    )


@router.post("/channels/youtube/callback", response_model=ChannelConnectionOut)
async def youtube_oauth_callback(
    body: ChannelCallbackRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ChannelConnectionOut:
    """Verify signed state, exchange OAuth code, fetch own channel, and store encrypted token."""
    verify_oauth_state(body.state, expected_owner_id=current_user.id)

    token_payload = await exchange_youtube_code(body.code.strip())
    access_token = str(token_payload.get("access_token") or "").strip()
    refresh_token = str(
        token_payload.get("refresh_token") or access_token
    ).strip()
    if not access_token or not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="OAuth code exchange returned incomplete tokens",
        )

    channel_info = await fetch_own_youtube_channel(access_token)
    channel_id = str(channel_info.get("channel_id") or "").strip()
    channel_title = str(channel_info.get("channel_title") or "Untitled Channel").strip()
    if not channel_id:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="YouTube channel response missing channel_id",
        )

    try:
        encrypted_token = encrypt_token(refresh_token)
    except ChannelCryptoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    scopes = str(token_payload.get("scope") or YOUTUBE_READONLY_SCOPE).strip()
    now = datetime.now(UTC)
    expires_at = now + timedelta(days=settings.channel_stats_retention_days)

    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        INSERT INTO connected_channels (
            owner_id, provider, channel_id, channel_title,
            scopes, encrypted_refresh_token, stats_fetched_at, expires_at
        )
        VALUES ($1, 'youtube', $2, $3, $4, $5, $6, $7)
        ON CONFLICT (owner_id, provider) DO UPDATE
        SET channel_id = EXCLUDED.channel_id,
            channel_title = EXCLUDED.channel_title,
            scopes = EXCLUDED.scopes,
            encrypted_refresh_token = EXCLUDED.encrypted_refresh_token,
            stats_fetched_at = EXCLUDED.stats_fetched_at,
            expires_at = EXCLUDED.expires_at,
            updated_at = NOW()
        RETURNING {_CHANNEL_PUBLIC_COLUMNS}
        """,
        current_user.id,
        channel_id,
        channel_title,
        scopes,
        encrypted_token,
        now,
        expires_at,
    )
    return _row_to_connection(row)


@router.get("/channels", response_model=list[ChannelConnectionOut])
async def list_channels(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> list[ChannelConnectionOut]:
    """List connected channels owned by the authenticated user (never returning tokens)."""
    pool = get_pool(request.app)
    rows = await pool.fetch(
        f"""
        SELECT {_CHANNEL_PUBLIC_COLUMNS}
        FROM connected_channels
        WHERE owner_id = $1
        ORDER BY created_at DESC
        """,
        current_user.id,
    )
    return [_row_to_connection(r) for r in rows]


@router.post("/channels/{connection_id}/sync", response_model=ChannelSyncOut)
async def sync_channel(
    connection_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ChannelSyncOut:
    """Refresh and persist up to 30-day bounded stats for the owner's channel."""
    valid_id = _validate_uuid(connection_id)
    pool = get_pool(request.app)
    conn_row = await pool.fetchrow(
        f"""
        SELECT {_CHANNEL_PUBLIC_COLUMNS}, encrypted_refresh_token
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

    try:
        refresh_token = decrypt_token(conn_row["encrypted_refresh_token"])
    except ChannelCryptoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    access_token = await refresh_youtube_access_token(refresh_token)
    fetched_videos = await fetch_own_channel_videos(
        access_token, conn_row["channel_id"]
    )

    now = datetime.now(UTC)
    expires_at = now + timedelta(days=settings.channel_stats_retention_days)

    saved_videos: list[ChannelVideoOut] = []
    for video in fetched_videos:
        v_row = await pool.fetchrow(
            f"""
            INSERT INTO channel_videos (
                connection_id, owner_id, video_id, title,
                view_count, like_count, comment_count,
                published_at, fetched_at, expires_at
            )
            VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            ON CONFLICT (connection_id, video_id) DO UPDATE
            SET title = EXCLUDED.title,
                view_count = EXCLUDED.view_count,
                like_count = EXCLUDED.like_count,
                comment_count = EXCLUDED.comment_count,
                published_at = EXCLUDED.published_at,
                fetched_at = EXCLUDED.fetched_at,
                expires_at = EXCLUDED.expires_at
            RETURNING {_CHANNEL_VIDEO_COLUMNS}
            """,
            valid_id,
            current_user.id,
            video["video_id"],
            video["title"],
            int(video.get("view_count") or 0),
            int(video.get("like_count") or 0),
            int(video.get("comment_count") or 0),
            video.get("published_at"),
            now,
            expires_at,
        )
        saved_videos.append(_row_to_video(v_row))

    updated_conn = await pool.fetchrow(
        f"""
        UPDATE connected_channels
        SET stats_fetched_at = $2,
            expires_at = $3,
            updated_at = NOW()
        WHERE id = $1::uuid AND owner_id = $4
        RETURNING {_CHANNEL_PUBLIC_COLUMNS}
        """,
        valid_id,
        now,
        expires_at,
        current_user.id,
    )

    return ChannelSyncOut(
        connection=_row_to_connection(updated_conn),
        synced_count=len(saved_videos),
        videos=saved_videos,
    )


@router.delete("/channels/{connection_id}")
async def disconnect_channel(
    connection_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Disconnect a channel, best-effort revoke its token, and hard-delete all data."""
    valid_id = _validate_uuid(connection_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        """
        SELECT id::text AS id, owner_id, encrypted_refresh_token
        FROM connected_channels
        WHERE id = $1::uuid
        """,
        valid_id,
    )
    if not row or row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel connection not found",
        )

    revoked = False
    try:
        raw_token = decrypt_token(row["encrypted_refresh_token"])
        revoked = await revoke_youtube_token(raw_token)
    except ChannelCryptoError:
        revoked = False

    await pool.execute(
        "DELETE FROM channel_videos WHERE connection_id = $1::uuid AND owner_id = $2",
        valid_id,
        current_user.id,
    )
    await pool.execute(
        "DELETE FROM connected_channels WHERE id = $1::uuid AND owner_id = $2",
        valid_id,
        current_user.id,
    )
    return {"deleted": True, "id": valid_id, "revoked": revoked}
