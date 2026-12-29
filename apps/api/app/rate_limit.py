"""In-memory per-client-IP sliding-window rate limiter and ASGI middleware."""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings


def extract_client_ip(
    forwarded_for: str | None,
    client_host: str | None,
) -> str:
    """Resolve client IP from X-Forwarded-For (first hop) or direct socket host."""
    if forwarded_for:
        first_hop = forwarded_for.split(",", 1)[0].strip()
        if first_hop:
            return first_hop
    if client_host:
        return client_host
    return "unknown"


class SlidingWindowRateLimiter:
    """Per-(bucket, client_ip) sliding-window counter with injectable clock."""

    def __init__(
        self,
        *,
        window_seconds: float = 60.0,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window_seconds = window_seconds
        self._time_fn = time_fn
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, bucket: str, client_ip: str, limit: int) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if limit <= 0:
            return True, 0

        now = self._time_fn()
        cutoff = now - self._window_seconds
        dq = self._buckets[(bucket, client_ip)]

        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, math.ceil((dq[0] + self._window_seconds) - now))
            return False, retry_after

        dq.append(now)
        return True, 0

    def reset(self) -> None:
        """Clear all recorded request timestamps (useful in tests)."""
        self._buckets.clear()


default_rate_limiter = SlidingWindowRateLimiter()


class RateLimitMiddleware:
    """Pure ASGI rate-limiting middleware (preserves SSE streaming without buffering)."""

    _INGEST_PATHS = frozenset({"/api/ingest", "/api/ingest/stream"})
    _CHAT_PATHS = frozenset({"/api/chat"})

    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: SlidingWindowRateLimiter | None = None,
        ingest_limit: int | None = None,
        chat_limit: int | None = None,
    ) -> None:
        self.app = app
        self.limiter = limiter or default_rate_limiter
        self._ingest_limit = ingest_limit
        self._chat_limit = chat_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in self._INGEST_PATHS:
            bucket = "ingest"
            limit = (
                self._ingest_limit
                if self._ingest_limit is not None
                else settings.rate_limit_ingest_per_min
            )
        elif path in self._CHAT_PATHS:
            bucket = "chat"
            limit = (
                self._chat_limit
                if self._chat_limit is not None
                else settings.rate_limit_chat_per_min
            )
        else:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        client = scope.get("client")
        client_host = client[0] if client else None
        client_ip = extract_client_ip(headers.get("x-forwarded-for"), client_host)

        allowed, retry_after = self.limiter.check(bucket, client_ip, limit)
        if not allowed:
            resp = JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded", "retry_after": retry_after},
                headers={"Retry-After": str(retry_after)},
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)
