"""Idempotency-Key handling (spec §18.1): "All POST endpoints accept Idempotency-Key header
(UUID). Same key within 24 hours returns original response without creating a duplicate."

Implemented as middleware rather than a per-endpoint dependency so it actually covers every POST
endpoint at once, matching the spec's literal "all POST endpoints" wording, instead of requiring
each new endpoint to remember to wire it in individually.

Cache key is scoped by (path, Idempotency-Key) — the header value is already meant to be a
client-generated UUID unique per logical operation, so no additional app/actor scoping is needed.

Like rate limiting (see app/core/rate_limit.py), this is an operational convenience, not a
security gate — if the cache Redis is unreachable, requests proceed without dedup rather than
failing outright.
"""

import base64
import json
import logging

from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import settings

logger = logging.getLogger(__name__)

_HEADER_NAME = "Idempotency-Key"


def _cache_key(path: str, idempotency_key: str) -> str:
    return f"vc:idem:{path}:{idempotency_key}"


class IdempotencyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method != "POST":
            return await call_next(request)

        idempotency_key = request.headers.get(_HEADER_NAME)
        if not idempotency_key:
            return await call_next(request)

        redis = request.app.state.cache_redis
        cache_key = _cache_key(request.url.path, idempotency_key)

        try:
            cached = await redis.get(cache_key)
        except RedisError:
            logger.warning("Idempotency lookup skipped — cache Redis unreachable", exc_info=True)
            return await call_next(request)

        if cached:
            payload = json.loads(cached)
            return Response(
                content=base64.b64decode(payload["body"]),
                status_code=payload["status_code"],
                media_type=payload.get("media_type"),
            )

        response = await call_next(request)

        body_chunks = [chunk async for chunk in response.body_iterator]
        body = b"".join(body_chunks)

        try:
            await redis.setex(
                cache_key,
                settings.idempotency_ttl_seconds,
                json.dumps({
                    "status_code": response.status_code,
                    "media_type": response.media_type,
                    "body": base64.b64encode(body).decode(),
                }),
            )
        except RedisError:
            logger.warning("Idempotency cache write skipped — cache Redis unreachable", exc_info=True)

        return Response(content=body, status_code=response.status_code, media_type=response.media_type)
