"""Authentication dependency supporting Clerk RS256 JWKS, HS256 JWT, and gated dev headers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from fastapi import HTTPException, Request, status

from app.config import settings

# ASN.1 DER DigestInfo prefix for SHA-256 in RSASSA-PKCS1-v1_5
_SHA256_DER_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
_JWKS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_JWKS_TTL_SECONDS = 300.0


@dataclass(frozen=True, slots=True)
class CurrentUser:
    id: str
    email: str | None = None
    auth_method: Literal["jwt", "dev_header"] = "jwt"


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _unauthorized(detail: str = "Authentication required") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _verify_rs256_jwk(signing_input: bytes, signature: bytes, jwk: dict[str, Any]) -> bool:
    """Verify RS256 PKCS#1 v1.5 signature using JWK modulus/exponent (stdlib only)."""
    if jwk.get("kty") != "RSA" or "n" not in jwk or "e" not in jwk:
        return False
    n_bytes = _b64url_decode(str(jwk["n"]))
    e_bytes = _b64url_decode(str(jwk["e"]))
    n = int.from_bytes(n_bytes, "big")
    e = int.from_bytes(e_bytes, "big")
    k = len(n_bytes)
    if len(signature) != k or k < len(_SHA256_DER_PREFIX) + 32 + 11:
        return False

    sig_int = int.from_bytes(signature, "big")
    if sig_int >= n:
        return False

    em = pow(sig_int, e, n).to_bytes(k, "big")
    digest = hashlib.sha256(signing_input).digest()
    t = _SHA256_DER_PREFIX + digest
    ps_len = k - len(t) - 3
    if ps_len < 8:
        return False
    expected = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    return hmac.compare_digest(em, expected)


async def _fetch_jwks(jwks_url: str) -> list[dict[str, Any]]:
    now = time.monotonic()
    cached = _JWKS_CACHE.get(jwks_url)
    if cached and (now - cached[0]) < _JWKS_TTL_SECONDS:
        return cached[1]

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(jwks_url)
        resp.raise_for_status()
        keys = resp.json().get("keys", [])
        if not isinstance(keys, list):
            raise ValueError("Invalid JWKS payload")
        _JWKS_CACHE[jwks_url] = (now, keys)
        return keys


def clear_jwks_cache() -> None:
    _JWKS_CACHE.clear()


async def verify_jwt_token(
    token: str,
    *,
    jwks_url: str | None = None,
    jwt_secret: str | None = None,
    issuer: str | None = None,
) -> CurrentUser:
    """Verify a Bearer JWT (RS256 via Clerk JWKS or HS256 via shared secret)."""
    parts = token.split(".")
    if len(parts) != 3:
        raise _unauthorized("Malformed bearer token")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise _unauthorized("Invalid bearer token encoding") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise _unauthorized("Invalid bearer token structure")

    alg = header.get("alg")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    if alg == "HS256":
        if not jwt_secret:
            raise _unauthorized("HS256 verification not configured")
        expected_sig = hmac.new(
            jwt_secret.encode("utf-8"), signing_input, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(signature, expected_sig):
            raise _unauthorized("Invalid bearer token signature")
    elif alg == "RS256":
        if not jwks_url:
            raise _unauthorized("JWKS verification not configured")
        try:
            keys = await _fetch_jwks(jwks_url)
        except Exception as exc:
            raise _unauthorized("Unable to verify token signing keys") from exc

        kid = header.get("kid")
        candidates = [k for k in keys if not kid or k.get("kid") == kid]
        if not any(_verify_rs256_jwk(signing_input, signature, jwk) for jwk in candidates):
            raise _unauthorized("Invalid bearer token signature")
    else:
        raise _unauthorized(f"Unsupported token algorithm: {alg}")

    now = time.time()
    exp = payload.get("exp")
    if exp is not None and (not isinstance(exp, (int, float)) or now >= float(exp)):
        raise _unauthorized("Bearer token expired")
    nbf = payload.get("nbf")
    if nbf is not None and isinstance(nbf, (int, float)) and now < float(nbf):
        raise _unauthorized("Bearer token not yet valid")

    if issuer and payload.get("iss") != issuer:
        raise _unauthorized("Invalid token issuer")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise _unauthorized("Token missing subject claim")

    email_raw = payload.get("email")
    email = str(email_raw).strip() if email_raw else None
    return CurrentUser(id=sub, email=email, auth_method="jwt")


async def get_current_user(request: Request) -> CurrentUser:
    """Resolve authenticated user via Bearer JWT, or gated X-User-Id in dev/test."""
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise _unauthorized("Invalid Authorization header")
        return await verify_jwt_token(
            token.strip(),
            jwks_url=settings.clerk_jwks_url,
            jwt_secret=settings.auth_jwt_secret,
            issuer=settings.clerk_issuer,
        )

    if settings.allow_dev_auth_header:
        dev_user = request.headers.get("x-user-id", "").strip()
        if dev_user:
            return CurrentUser(id=dev_user, auth_method="dev_header")

    raise _unauthorized("Authentication required")
