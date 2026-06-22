"""Rate limiting middleware (spec §20 Phase E deliverable — "Rate limiting").

Spec gives no numbers, no per-endpoint rules, and no stated dimension (per-app? per-subscription?
per-IP?) — see SPEC_DRIFT_LOG.md. Implemented as a simple fixed-window counter keyed by client IP,
since that's the only dimension available without decoding (and trusting) an unverified JWT inside
middleware, before Gate 1 has run.

Unlike GateKeeper JWKS (spec §19 — hard dependency, fail-closed by design), rate limiting and
idempotency are operational conveniences, not security gates. If the cache Redis is unreachable,
this middleware logs and lets the request through rather than taking the whole API down — a
transient Redis blip must never become an outage for every endpoint.
"""

import logging
import time

from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings

logger = logging.getLogger(__name__)


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path in ("/healthz", "/docs", "/openapi.json", "/redoc"):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        window = int(time.time() // settings.rate_limit_window_seconds)
        key = f"vc:ratelimit:{client_ip}:{window}"

        try:
            redis = request.app.state.cache_redis
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, settings.rate_limit_window_seconds)
        except RedisError:
            logger.warning("Rate limit check skipped — cache Redis unreachable", exc_info=True)
            return await call_next(request)

        if count > settings.rate_limit_requests_per_window:
            return JSONResponse(
                status_code=429,
                content={"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests", "details": None}},
                headers={"Retry-After": str(settings.rate_limit_window_seconds)},
            )

        return await call_next(request)
