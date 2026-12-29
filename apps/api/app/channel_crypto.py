"""Symmetric authenticated token encryption for OAuth channel tokens.

Uses a self-contained authenticated stream cipher + Encrypt-then-MAC HMAC-SHA256
with random 16-byte nonces (versioned ``v1:...`` format) so zero external crypto
packages are required while ensuring confidentiality and integrity.
Raw tokens and encryption keys are never logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from app.config import settings

_VERSION_PREFIX = b"v1:"
_NONCE_LEN = 16
_MAC_LEN = 32


class ChannelCryptoError(RuntimeError):
    """Raised when token encryption/decryption fails or key is unconfigured."""


def _resolve_master_key(key: str | None = None) -> bytes:
    raw_key = (key if key is not None else settings.channel_token_key) or ""
    raw_key = raw_key.strip()
    if not raw_key:
        if settings.allow_dev_auth_header:
            raw_key = f"dev-fallback:{settings.auth_jwt_secret or 'creatorjoy-test-key'}"
        else:
            raise ChannelCryptoError("CHANNEL_TOKEN_KEY is not configured")
    return hashlib.sha256(raw_key.encode("utf-8")).digest()


def _derive_subkeys(master_key: bytes) -> tuple[bytes, bytes]:
    enc_key = hmac.new(master_key, b"creatorjoy:channel-enc", hashlib.sha256).digest()
    mac_key = hmac.new(master_key, b"creatorjoy:channel-mac", hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    while sum(len(b) for b in blocks) < length:
        msg = nonce + counter.to_bytes(4, "big")
        blocks.append(hmac.new(enc_key, msg, hashlib.sha256).digest())
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_token(plaintext: str, *, key: str | None = None) -> str:
    """Encrypt an OAuth token string into a versioned base64url envelope."""
    if not plaintext:
        raise ChannelCryptoError("Cannot encrypt empty token")

    master_key = _resolve_master_key(key)
    enc_key, mac_key = _derive_subkeys(master_key)
    nonce = secrets.token_bytes(_NONCE_LEN)
    plain_bytes = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(plain_bytes))
    ciphertext = bytes(a ^ b for a, b in zip(plain_bytes, stream, strict=True))
    body = _VERSION_PREFIX + nonce + ciphertext
    mac = hmac.new(mac_key, body, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(body + mac).decode("ascii")


def decrypt_token(token: str, *, key: str | None = None) -> str:
    """Decrypt and verify an encrypted OAuth token envelope."""
    if not token:
        raise ChannelCryptoError("Cannot decrypt empty token")

    master_key = _resolve_master_key(key)
    enc_key, mac_key = _derive_subkeys(master_key)
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
    except Exception as exc:
        raise ChannelCryptoError("Malformed encrypted token encoding") from exc

    min_len = len(_VERSION_PREFIX) + _NONCE_LEN + _MAC_LEN + 1
    if len(raw) < min_len or not raw.startswith(_VERSION_PREFIX):
        raise ChannelCryptoError("Invalid encrypted token envelope")

    body = raw[:-_MAC_LEN]
    mac = raw[-_MAC_LEN:]
    expected_mac = hmac.new(mac_key, body, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ChannelCryptoError("Encrypted token integrity check failed")

    nonce = body[len(_VERSION_PREFIX) : len(_VERSION_PREFIX) + _NONCE_LEN]
    ciphertext = body[len(_VERSION_PREFIX) + _NONCE_LEN :]
    stream = _keystream(enc_key, nonce, len(ciphertext))
    plain_bytes = bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))
    try:
        return plain_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ChannelCryptoError("Decrypted token payload is not valid UTF-8") from exc
