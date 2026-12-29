"""Unit and integration tests for F7 authentication and owner-scoped /api/projects."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import _SHA256_DER_PREFIX, clear_jwks_cache
from app.routes.projects import router as projects_router


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_hs256_jwt(payload: dict[str, Any], secret: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    body = _b64url(json.dumps(payload).encode("utf-8"))
    signing_input = f"{header}.{body}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{body}.{_b64url(sig)}"


def _make_rs256_test_keypair_and_jwt(
    payload: dict[str, Any], *, kid: str = "test-key-1"
) -> tuple[dict[str, Any], str]:
    """Generate a deterministic pure-Python 1024-bit RSA test keypair + RS256 JWT."""
    # Two verified Mersenne primes (test-only RSA keypair; never used for production)
    p = (1 << 521) - 1
    q = (1 << 607) - 1
    n = p * q
    e = 65537
    phi = (p - 1) * (q - 1)
    d = pow(e, -1, phi)

    k = (n.bit_length() + 7) // 8
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT", "kid": kid}).encode("utf-8"))
    body = _b64url(json.dumps(payload).encode("utf-8"))
    signing_input = f"{header}.{body}".encode("ascii")

    digest = hashlib.sha256(signing_input).digest()
    t = _SHA256_DER_PREFIX + digest
    ps_len = k - len(t) - 3
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    sig_bytes = sig_int.to_bytes(k, "big")

    n_bytes = n.to_bytes(k, "big")
    e_bytes = e.to_bytes((e.bit_length() + 7) // 8, "big")
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64url(n_bytes),
        "e": _b64url(e_bytes),
    }
    return jwk, f"{header}.{body}.{_b64url(sig_bytes)}"


class _FakeProjectsPool:
    """In-memory asyncpg.Pool stand-in for testing /api/projects SQL queries."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        owner_id = args[0]
        owned = [r for r in self.rows.values() if r["owner_id"] == owner_id]
        owned.sort(key=lambda r: r["created_at"], reverse=True)
        return owned

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        if sql.strip().upper().startswith("INSERT INTO PROJECTS"):
            now = datetime.now(UTC)
            pid = str(uuid.uuid4())
            row = {
                "id": pid,
                "owner_id": args[0],
                "title": args[1],
                "video_a_url": args[2],
                "video_b_url": args[3],
                "video_a_id": args[4],
                "video_b_id": args[5],
                "thread_id": args[6],
                "created_at": now,
                "updated_at": now,
            }
            self.rows[pid] = row
            return row

        pid = args[0]
        return self.rows.get(pid)

    async def execute(self, sql: str, *args: Any) -> str:
        pid, owner_id = args[0], args[1]
        row = self.rows.get(pid)
        if row and row["owner_id"] == owner_id:
            del self.rows[pid]
            return "DELETE 1"
        return "DELETE 0"


def _build_projects_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(projects_router, prefix="/api")
    app.state.db_pool = _FakeProjectsPool()
    return app


def test_projects_require_auth_and_reject_dev_header_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.auth.settings.allow_dev_auth_header", False)
    app = _build_projects_test_app()
    client = TestClient(app)

    assert client.get("/api/projects").status_code == 401
    assert (
        client.post(
            "/api/projects",
            json={
                "title": "Test",
                "video_a_url": "https://www.youtube.com/watch?v=ok-plXXHlWw",
                "video_b_url": "https://www.youtube.com/watch?v=x7X9w_GIm1s",
            },
        ).status_code
        == 401
    )
    # Spoofed dev header is ignored when allow_dev_auth_header is False
    assert client.get("/api/projects", headers={"X-User-Id": "attacker"}).status_code == 401


def test_projects_owner_scoping_with_dev_header_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.auth.settings.allow_dev_auth_header", True)
    app = _build_projects_test_app()
    client = TestClient(app)

    user_a = {"X-User-Id": "user_a"}
    user_b = {"X-User-Id": "user_b"}

    # Invalid YouTube URL fails cleanly
    bad_resp = client.post(
        "/api/projects",
        headers=user_a,
        json={
            "title": "Bad URL",
            "video_a_url": "https://instagram.com/reel/123",
            "video_b_url": "https://www.youtube.com/watch?v=x7X9w_GIm1s",
        },
    )
    assert bad_resp.status_code == 422

    # User A creates a project
    create_resp = client.post(
        "/api/projects",
        headers=user_a,
        json={
            "title": "HTML vs Python",
            "video_a_url": "https://www.youtube.com/watch?v=ok-plXXHlWw",
            "video_b_url": "https://www.youtube.com/watch?v=x7X9w_GIm1s",
        },
    )
    assert create_resp.status_code == 201
    proj = create_resp.json()
    assert proj["owner_id"] == "user_a"
    assert proj["video_a_id"] == "ok-plXXHlWw"
    assert proj["video_b_id"] == "x7X9w_GIm1s"
    proj_id = proj["id"]

    # User A sees it in list and can GET it
    assert [p["id"] for p in client.get("/api/projects", headers=user_a).json()] == [proj_id]
    assert client.get(f"/api/projects/{proj_id}", headers=user_a).status_code == 200

    # User B cannot list, read, or delete User A's project
    assert client.get("/api/projects", headers=user_b).json() == []
    assert client.get(f"/api/projects/{proj_id}", headers=user_b).status_code == 404
    assert client.delete(f"/api/projects/{proj_id}", headers=user_b).status_code == 404

    # User A's project is still intact, and User A can delete it
    assert client.get(f"/api/projects/{proj_id}", headers=user_a).status_code == 200
    del_resp = client.delete(f"/api/projects/{proj_id}", headers=user_a)
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "id": proj_id}
    assert client.get(f"/api/projects/{proj_id}", headers=user_a).status_code == 404


def test_bearer_hs256_and_rs256_jwks_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_jwks_cache()
    monkeypatch.setattr("app.auth.settings.allow_dev_auth_header", False)
    monkeypatch.setattr("app.auth.settings.auth_jwt_secret", "super-secret-signing-key")
    monkeypatch.setattr("app.auth.settings.clerk_jwks_url", "https://clerk.example/.well-known/jwks.json")
    monkeypatch.setattr("app.auth.settings.clerk_issuer", "https://clerk.example")

    app = _build_projects_test_app()
    client = TestClient(app)

    now = int(time.time())
    hs_token = _make_hs256_jwt(
        {"sub": "clerk_user_hs", "iss": "https://clerk.example", "exp": now + 300},
        "super-secret-signing-key",
    )
    expired_token = _make_hs256_jwt(
        {"sub": "clerk_user_hs", "iss": "https://clerk.example", "exp": now - 10},
        "super-secret-signing-key",
    )
    wrong_iss_token = _make_hs256_jwt(
        {"sub": "clerk_user_hs", "iss": "https://evil.example", "exp": now + 300},
        "super-secret-signing-key",
    )

    assert client.get("/api/projects", headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401
    assert client.get("/api/projects", headers={"Authorization": f"Bearer {wrong_iss_token}"}).status_code == 401

    created = client.post(
        "/api/projects",
        headers={"Authorization": f"Bearer {hs_token}"},
        json={
            "title": "JWT Project",
            "video_a_url": "https://youtu.be/ok-plXXHlWw",
            "video_b_url": "https://www.youtube.com/shorts/x7X9w_GIm1s",
        },
    )
    assert created.status_code == 201
    assert created.json()["owner_id"] == "clerk_user_hs"

    # RS256 JWKS verification (Clerk-style)
    jwk, rs_token = _make_rs256_test_keypair_and_jwt(
        {"sub": "clerk_user_rs", "iss": "https://clerk.example", "exp": now + 300}
    )
    with patch("app.auth._fetch_jwks", new=AsyncMock(return_value=[jwk])):
        rs_list = client.get(
            "/api/projects", headers={"Authorization": f"Bearer {rs_token}"}
        )
        assert rs_list.status_code == 200
        # RS256 user does not see HS256 user's project
        assert rs_list.json() == []
