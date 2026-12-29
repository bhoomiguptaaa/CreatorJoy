"""Unit and integration tests for the sliding-window rate limiter."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.rate_limit import (
    RateLimitMiddleware,
    SlidingWindowRateLimiter,
    extract_client_ip,
)


def test_extract_client_ip_prefers_first_forwarded_hop() -> None:
    assert extract_client_ip("203.0.113.9, 10.0.0.1", "127.0.0.1") == "203.0.113.9"
    assert extract_client_ip("  198.51.100.4 ", "127.0.0.1") == "198.51.100.4"
    assert extract_client_ip(None, "127.0.0.1") == "127.0.0.1"
    assert extract_client_ip("", None) == "unknown"


def test_sliding_window_limiter_allows_blocks_and_expires() -> None:
    clock = [100.0]
    limiter = SlidingWindowRateLimiter(window_seconds=60.0, time_fn=lambda: clock[0])

    assert limiter.check("ingest", "1.2.3.4", 2) == (True, 0)
    clock[0] = 110.0
    assert limiter.check("ingest", "1.2.3.4", 2) == (True, 0)

    # 3rd request at t=115 is blocked; oldest entry is t=100, expires at t=160 -> 45s
    clock[0] = 115.0
    allowed, retry_after = limiter.check("ingest", "1.2.3.4", 2)
    assert allowed is False
    assert retry_after == 45

    # Other IP and other bucket remain unaffected
    assert limiter.check("ingest", "5.6.7.8", 2) == (True, 0)
    assert limiter.check("chat", "1.2.3.4", 2) == (True, 0)

    # Advance past oldest entry (t=160.1) -> slot opens
    clock[0] = 160.1
    assert limiter.check("ingest", "1.2.3.4", 2) == (True, 0)

    # Reset clears all buckets
    limiter.reset()
    assert limiter.check("ingest", "1.2.3.4", 1) == (True, 0)


def test_rate_limit_middleware_enforces_429_and_exempts_healthz() -> None:
    clock = [500.0]
    limiter = SlidingWindowRateLimiter(window_seconds=60.0, time_fn=lambda: clock[0])

    app = FastAPI()
    app.add_middleware(
        RateLimitMiddleware,
        limiter=limiter,
        ingest_limit=2,
        chat_limit=3,
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/ingest")
    def ingest() -> dict[str, str]:
        return {"status": "ingested"}

    @app.get("/api/ingest/stream")
    def ingest_stream() -> dict[str, str]:
        return {"status": "stream"}

    @app.get("/api/chat")
    def chat() -> dict[str, str]:
        return {"status": "chat"}

    client = TestClient(app)
    headers_a = {"X-Forwarded-For": "203.0.113.10, 10.0.0.2"}
    headers_b = {"X-Forwarded-For": "203.0.113.20"}

    # Ingest shares quota across POST /api/ingest and GET /api/ingest/stream
    assert client.post("/api/ingest", headers=headers_a).status_code == 200
    assert client.get("/api/ingest/stream", headers=headers_a).status_code == 200

    blocked = client.post("/api/ingest", headers=headers_a)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) == 60
    assert blocked.json() == {"detail": "Rate limit exceeded", "retry_after": 60}

    # Different client IP still allowed
    assert client.post("/api/ingest", headers=headers_b).status_code == 200

    # Chat has its own limit (3/min)
    for _ in range(3):
        assert client.get("/api/chat", headers=headers_a).status_code == 200
    chat_blocked = client.get("/api/chat", headers=headers_a)
    assert chat_blocked.status_code == 429
    assert chat_blocked.headers["Retry-After"] == "60"
    assert chat_blocked.json()["detail"] == "Rate limit exceeded"

    # Health check stays exempt even when both buckets are exhausted
    for _ in range(5):
        assert client.get("/healthz", headers=headers_a).status_code == 200

    # Advance window past 60s -> allowed again
    clock[0] = 561.0
    assert client.post("/api/ingest", headers=headers_a).status_code == 200
    assert client.get("/api/chat", headers=headers_a).status_code == 200
