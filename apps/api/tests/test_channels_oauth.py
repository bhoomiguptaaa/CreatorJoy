"""Unit and integration tests for F8 YouTube OAuth, ownership, and 30-day retention."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.channel_crypto import ChannelCryptoError, decrypt_token, encrypt_token
from app.config import settings
from app.routes.channels import (
    YOUTUBE_READONLY_SCOPE,
    purge_expired_channel_stats,
    sign_oauth_state,
)
from app.routes.channels import router as channels_router


class _FakeChannelsPool:
    """In-memory asyncpg.Pool stand-in for testing /api/channels SQL operations."""

    def __init__(self) -> None:
        self.channels: dict[str, dict[str, Any]] = {}
        self.videos: dict[str, dict[str, Any]] = {}

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        upper = sql.strip().upper()
        if "FROM CONNECTED_CHANNELS" in upper:
            owner_id = args[0]
            rows = [c for c in self.channels.values() if c["owner_id"] == owner_id]
            rows.sort(key=lambda r: r["created_at"], reverse=True)
            return [
                {k: v for k, v in r.items() if k != "encrypted_refresh_token"}
                for r in rows
            ]
        if upper.startswith("DELETE FROM CHANNEL_VIDEOS"):
            now = datetime.now(UTC)
            expired_ids = [
                vid for vid, v in self.videos.items() if v["expires_at"] <= now
            ]
            for vid in expired_ids:
                del self.videos[vid]
            return [{"id": vid} for vid in expired_ids]
        if upper.startswith("UPDATE CONNECTED_CHANNELS"):
            now = datetime.now(UTC)
            cleared: list[dict[str, Any]] = []
            for c in self.channels.values():
                if c["expires_at"] is not None and c["expires_at"] <= now:
                    c["stats_fetched_at"] = None
                    c["expires_at"] = None
                    c["updated_at"] = now
                    cleared.append({"id": c["id"]})
            return cleared
        return []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        upper = sql.strip().upper()
        if upper.startswith("INSERT INTO CONNECTED_CHANNELS"):
            owner_id, channel_id, title, scopes, enc_tok, now, expires_at = args
            existing = next(
                (
                    c
                    for c in self.channels.values()
                    if c["owner_id"] == owner_id and c["provider"] == "youtube"
                ),
                None,
            )
            if existing:
                existing.update(
                    {
                        "channel_id": channel_id,
                        "channel_title": title,
                        "scopes": scopes,
                        "encrypted_refresh_token": enc_tok,
                        "stats_fetched_at": now,
                        "expires_at": expires_at,
                        "updated_at": now,
                    }
                )
                return {
                    k: v
                    for k, v in existing.items()
                    if k != "encrypted_refresh_token"
                }

            cid = str(uuid.uuid4())
            row = {
                "id": cid,
                "owner_id": owner_id,
                "provider": "youtube",
                "channel_id": channel_id,
                "channel_title": title,
                "scopes": scopes,
                "encrypted_refresh_token": enc_tok,
                "stats_fetched_at": now,
                "expires_at": expires_at,
                "created_at": now,
                "updated_at": now,
            }
            self.channels[cid] = row
            return {
                k: v for k, v in row.items() if k != "encrypted_refresh_token"
            }

        if upper.startswith("INSERT INTO CHANNEL_VIDEOS"):
            (
                conn_id,
                owner_id,
                video_id,
                title,
                views,
                likes,
                comments,
                published_at,
                now,
                expires_at,
            ) = args
            existing = next(
                (
                    v
                    for v in self.videos.values()
                    if v["connection_id"] == conn_id and v["video_id"] == video_id
                ),
                None,
            )
            if existing:
                existing.update(
                    {
                        "title": title,
                        "view_count": views,
                        "like_count": likes,
                        "comment_count": comments,
                        "published_at": published_at,
                        "fetched_at": now,
                        "expires_at": expires_at,
                    }
                )
                return existing
            vid_pk = str(uuid.uuid4())
            v_row = {
                "id": vid_pk,
                "connection_id": conn_id,
                "owner_id": owner_id,
                "video_id": video_id,
                "title": title,
                "view_count": views,
                "like_count": likes,
                "comment_count": comments,
                "published_at": published_at,
                "fetched_at": now,
                "expires_at": expires_at,
            }
            self.videos[vid_pk] = v_row
            return v_row

        if upper.startswith("UPDATE CONNECTED_CHANNELS"):
            conn_id, now, expires_at, owner_id = args
            c = self.channels.get(conn_id)
            if not c or c["owner_id"] != owner_id:
                return None
            c["stats_fetched_at"] = now
            c["expires_at"] = expires_at
            c["updated_at"] = now
            return {k: v for k, v in c.items() if k != "encrypted_refresh_token"}

        if "FROM CONNECTED_CHANNELS" in upper:
            conn_id = args[0]
            return self.channels.get(conn_id)

        return None

    async def execute(self, sql: str, *args: Any) -> str:
        upper = sql.strip().upper()
        if upper.startswith("DELETE FROM CHANNEL_VIDEOS"):
            conn_id, owner_id = args
            to_del = [
                k
                for k, v in self.videos.items()
                if v["connection_id"] == conn_id and v["owner_id"] == owner_id
            ]
            for k in to_del:
                del self.videos[k]
            return f"DELETE {len(to_del)}"
        if upper.startswith("DELETE FROM CONNECTED_CHANNELS"):
            conn_id, owner_id = args
            c = self.channels.get(conn_id)
            if c and c["owner_id"] == owner_id:
                del self.channels[conn_id]
                return "DELETE 1"
            return "DELETE 0"
        return "OK"


def _make_client() -> tuple[TestClient, _FakeChannelsPool]:
    app = FastAPI()
    pool = _FakeChannelsPool()
    app.state.db_pool = pool
    app.include_router(channels_router, prefix="/api")
    return TestClient(app), pool


def test_channel_crypto_round_trip_and_missing_key_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    monkeypatch.setattr(settings, "channel_token_key", None)

    with pytest.raises(ChannelCryptoError, match="CHANNEL_TOKEN_KEY"):
        encrypt_token("ya29.secret-refresh-token")

    monkeypatch.setattr(settings, "channel_token_key", "unit-test-32-byte-secret")
    c1 = encrypt_token("1//refresh-token-value")
    c2 = encrypt_token("1//refresh-token-value")
    assert c1 != c2  # random 16-byte nonce per encryption
    assert "1//refresh-token-value" not in c1
    assert decrypt_token(c1) == "1//refresh-token-value"
    assert decrypt_token(c2) == "1//refresh-token-value"

    tampered = c1[:-2] + ("A" if c1[-2:] != "AA" else "BB")
    with pytest.raises(ChannelCryptoError):
        decrypt_token(tampered)


def test_channels_require_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    client, _ = _make_client()
    fake_id = str(uuid.uuid4())

    assert client.get("/api/channels/youtube/authorize").status_code == 401
    assert (
        client.post(
            "/api/channels/youtube/callback",
            json={"code": "abc", "state": "xyz"},
        ).status_code
        == 401
    )
    assert client.get("/api/channels").status_code == 401
    assert client.post(f"/api/channels/{fake_id}/sync").status_code == 401
    assert client.delete(f"/api/channels/{fake_id}").status_code == 401

    # Spoofed dev header rejected when allow_dev_auth_header=False
    assert (
        client.get("/api/channels", headers={"X-User-Id": "attacker"}).status_code
        == 401
    )


def test_oauth_state_validation_and_user_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    monkeypatch.setattr(settings, "google_oauth_client_id", "test-client-id")
    monkeypatch.setattr(settings, "google_oauth_client_secret", "test-client-secret")
    monkeypatch.setattr(
        settings, "google_oauth_redirect_uri", "http://localhost:3000/oauth/callback"
    )
    monkeypatch.setattr(settings, "channel_oauth_state_secret", "state-secret-123")
    monkeypatch.setattr(settings, "channel_token_key", "token-secret-456")

    client, _ = _make_client()
    user_a = {"X-User-Id": "user-a"}
    user_b = {"X-User-Id": "user-b"}

    auth_resp = client.get("/api/channels/youtube/authorize", headers=user_a)
    assert auth_resp.status_code == 200
    body = auth_resp.json()
    assert "accounts.google.com/o/oauth2/v2/auth" in body["authorize_url"]
    assert "youtube.readonly" in body["authorize_url"]
    assert body["state"]

    # Tampered signature rejected
    bad_state = body["state"][:-1] + ("0" if body["state"][-1] != "0" else "1")
    r_tampered = client.post(
        "/api/channels/youtube/callback",
        headers=user_a,
        json={"code": "code-1", "state": bad_state},
    )
    assert r_tampered.status_code == 400

    # Expired state rejected
    expired_state = sign_oauth_state("user-a", ttl_seconds=-10)
    r_expired = client.post(
        "/api/channels/youtube/callback",
        headers=user_a,
        json={"code": "code-1", "state": expired_state},
    )
    assert r_expired.status_code == 400

    # Cross-user state hijacking rejected
    r_wrong_user = client.post(
        "/api/channels/youtube/callback",
        headers=user_b,
        json={"code": "code-1", "state": body["state"]},
    )
    assert r_wrong_user.status_code == 400


def test_channel_oauth_sync_isolation_and_cascade_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    monkeypatch.setattr(settings, "google_oauth_client_id", "test-client-id")
    monkeypatch.setattr(settings, "google_oauth_client_secret", "test-client-secret")
    monkeypatch.setattr(
        settings, "google_oauth_redirect_uri", "http://localhost:3000/oauth/callback"
    )
    monkeypatch.setattr(settings, "channel_oauth_state_secret", "state-secret-123")
    monkeypatch.setattr(settings, "channel_token_key", "token-secret-456")

    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}
    user_b = {"X-User-Id": "creator-b"}

    auth_resp = client.get("/api/channels/youtube/authorize", headers=user_a)
    state = auth_resp.json()["state"]

    raw_refresh = "1//super-secret-refresh-token"
    with (
        patch(
            "app.routes.channels.exchange_youtube_code",
            new=AsyncMock(
                return_value={
                    "access_token": "ya29.access-1",
                    "refresh_token": raw_refresh,
                    "scope": YOUTUBE_READONLY_SCOPE,
                }
            ),
        ),
        patch(
            "app.routes.channels.fetch_own_youtube_channel",
            new=AsyncMock(
                return_value={
                    "channel_id": "UC_CREATOR_A",
                    "channel_title": "Creator A Studio",
                }
            ),
        ),
    ):
        cb_resp = client.post(
            "/api/channels/youtube/callback",
            headers=user_a,
            json={"code": "oauth-code-a", "state": state},
        )

    assert cb_resp.status_code == 200
    conn = cb_resp.json()
    conn_id = conn["id"]
    assert conn["channel_id"] == "UC_CREATOR_A"
    assert conn["channel_title"] == "Creator A Studio"
    assert YOUTUBE_READONLY_SCOPE in conn["scopes"]
    # Tokens are never exposed in API output
    assert "encrypted_refresh_token" not in conn
    assert "refresh_token" not in conn
    assert raw_refresh not in cb_resp.text

    # Stored DB row contains encrypted token (never plaintext)
    stored = pool.channels[conn_id]
    assert stored["encrypted_refresh_token"] != raw_refresh
    assert decrypt_token(stored["encrypted_refresh_token"]) == raw_refresh

    # Owner scoping on GET /api/channels
    list_a = client.get("/api/channels", headers=user_a)
    assert list_a.status_code == 200
    assert len(list_a.json()) == 1
    assert "encrypted_refresh_token" not in list_a.json()[0]
    assert client.get("/api/channels", headers=user_b).json() == []

    # User B cannot sync or delete User A's channel
    assert client.post(f"/api/channels/{conn_id}/sync", headers=user_b).status_code == 404
    assert client.delete(f"/api/channels/{conn_id}", headers=user_b).status_code == 404
    assert conn_id in pool.channels

    # User A syncs channel videos
    with (
        patch(
            "app.routes.channels.refresh_youtube_access_token",
            new=AsyncMock(return_value="ya29.fresh-access"),
        ),
        patch(
            "app.routes.channels.fetch_own_channel_videos",
            new=AsyncMock(
                return_value=[
                    {
                        "video_id": "vid_001",
                        "title": "My Hook Breakdown",
                        "view_count": 12500,
                        "like_count": 900,
                        "comment_count": 45,
                        "published_at": datetime.now(UTC),
                    }
                ]
            ),
        ),
    ):
        sync_resp = client.post(f"/api/channels/{conn_id}/sync", headers=user_a)

    assert sync_resp.status_code == 200
    sync_body = sync_resp.json()
    assert sync_body["synced_count"] == 1
    assert sync_body["videos"][0]["video_id"] == "vid_001"
    assert len(pool.videos) == 1

    # Disconnect calls best-effort revoke (even if revoke fails) and hard-deletes both tables
    with patch(
        "app.routes.channels.revoke_youtube_token",
        new=AsyncMock(return_value=False),
    ) as mock_revoke:
        del_resp = client.delete(f"/api/channels/{conn_id}", headers=user_a)

    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "id": conn_id, "revoked": False}
    mock_revoke.assert_awaited_once_with(raw_refresh)
    assert pool.channels == {}
    assert pool.videos == {}


@pytest.mark.asyncio
async def test_purge_expired_channel_stats_enforces_30_day_cap() -> None:
    pool = _FakeChannelsPool()
    now = datetime.now(UTC)
    conn_id = str(uuid.uuid4())
    pool.channels[conn_id] = {
        "id": conn_id,
        "owner_id": "creator-a",
        "provider": "youtube",
        "channel_id": "UC_A",
        "channel_title": "Creator A",
        "scopes": YOUTUBE_READONLY_SCOPE,
        "encrypted_refresh_token": "enc",
        "stats_fetched_at": now - timedelta(days=31),
        "expires_at": now - timedelta(hours=1),
        "created_at": now - timedelta(days=31),
        "updated_at": now - timedelta(days=31),
    }
    pool.videos["expired"] = {
        "id": "expired",
        "connection_id": conn_id,
        "owner_id": "creator-a",
        "video_id": "old_vid",
        "title": "Old Video",
        "view_count": 100,
        "like_count": 10,
        "comment_count": 1,
        "published_at": now - timedelta(days=35),
        "fetched_at": now - timedelta(days=31),
        "expires_at": now - timedelta(minutes=5),
    }
    pool.videos["fresh"] = {
        "id": "fresh",
        "connection_id": conn_id,
        "owner_id": "creator-a",
        "video_id": "fresh_vid",
        "title": "Fresh Video",
        "view_count": 200,
        "like_count": 20,
        "comment_count": 2,
        "published_at": now - timedelta(days=2),
        "fetched_at": now - timedelta(days=1),
        "expires_at": now + timedelta(days=29),
    }

    summary = await purge_expired_channel_stats(pool)
    assert summary == {"deleted_videos": 1, "cleared_channels": 1}
    assert "expired" not in pool.videos
    assert "fresh" in pool.videos
    assert pool.channels[conn_id]["stats_fetched_at"] is None
    assert pool.channels[conn_id]["expires_at"] is None
