"""Security headers and sliding-window rate-limiting middleware."""

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings

_PRUNE_INTERVAL_SECONDS = 300.0
_MAX_TRACKED_BUCKETS = 10_000


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach defensive HTTP security headers to every API response."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        if request.url.path.startswith("/api/v1/auth"):
            response.headers["Cache-Control"] = "no-store"
        return response


def _resolve_client_ip(scope: Scope, *, trust_proxy_headers: bool) -> str:
    """Resolve client IP, using proxy headers only when explicitly trusted."""
    if trust_proxy_headers:
        headers = dict(scope.get("headers") or [])
        forwarded = headers.get(b"x-forwarded-for")
        if forwarded:
            first_ip = str(forwarded.decode("latin-1").split(",", 1)[0].strip())
            if first_ip:
                return first_ip
        real_ip = headers.get(b"x-real-ip")
        if real_ip:
            ip = str(real_ip.decode("latin-1").strip())
            if ip:
                return ip
    client = scope.get("client")
    if client and client[0]:
        return str(client[0])
    return "unknown"


class RateLimitMiddleware:
    """Pure ASGI in-memory sliding-window rate limiter with stale-bucket eviction."""

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self._enabled = settings.rate_limit_enabled
        self._default_limit = settings.rate_limit_requests_per_minute
        self._auth_limit = settings.auth_rate_limit_per_minute
        self._trust_proxy_headers = settings.trust_proxy_headers
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._last_prune = time.monotonic()

    def _prune_stale(self, now: float, cutoff: float) -> None:
        if (
            now - self._last_prune < _PRUNE_INTERVAL_SECONDS
            and len(self._windows) < _MAX_TRACKED_BUCKETS
        ):
            return
        stale_keys = [
            key
            for key, timestamps in self._windows.items()
            if not timestamps or timestamps[-1] < cutoff
        ]
        for key in stale_keys:
            del self._windows[key]
        self._last_prune = now

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._enabled:
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if path.endswith("/health"):
            await self.app(scope, receive, send)
            return

        client_ip = _resolve_client_ip(
            scope,
            trust_proxy_headers=self._trust_proxy_headers,
        )
        is_auth = path.startswith("/api/v1/auth")
        bucket_key = f"{client_ip}:{'auth' if is_auth else 'api'}"
        limit = self._auth_limit if is_auth else self._default_limit

        now = time.monotonic()
        cutoff = now - 60.0
        self._prune_stale(now, cutoff)

        timestamps = self._windows[bucket_key]
        while timestamps and timestamps[0] < cutoff:
            timestamps.popleft()

        if len(timestamps) >= limit:
            response = JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": "60", "X-RateLimit-Limit": str(limit)},
                content={
                    "error": {
                        "code": "rate_limit_exceeded",
                        "message": "Too many requests; please retry shortly.",
                    }
                },
            )
            await response(scope, receive, send)
            return

        timestamps.append(now)
        remaining = str(max(0, limit - len(timestamps)))
        limit_header = str(limit)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.append((b"x-ratelimit-limit", limit_header.encode("latin-1")))
                headers.append((b"x-ratelimit-remaining", remaining.encode("latin-1")))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
