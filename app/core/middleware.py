from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings
from app.core.errors import error_response

_PUBLIC_PREFIXES = ("/health", "/docs", "/openapi.json", "/redoc", "/static", "/favicon.ico")
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_rate_lock = threading.Lock()


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        declared = request.headers.get("content-length")
        if declared:
            try:
                if int(declared) > settings.max_request_bytes:
                    return error_response(413, "request_too_large", "Request body is too large")
            except ValueError:
                return error_response(400, "invalid_content_length", "Invalid Content-Length header")
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith(_PUBLIC_PREFIXES) or path == "/":
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        identity = request.headers.get("x-api-key") or request.headers.get("authorization") or client_ip
        key = f"{client_ip}:{identity}"
        now = time.monotonic()
        window = settings.rate_limit_window_seconds

        with _rate_lock:
            bucket = _rate_buckets[key]
            while bucket and now - bucket[0] >= window:
                bucket.popleft()
            if len(bucket) >= settings.rate_limit_requests:
                return error_response(429, "rate_limited", "Too many requests", request_id=getattr(request.state, "request_id", None))
            bucket.append(now)

        return await call_next(request)
