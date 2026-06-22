"""VaultCore FastAPI entrypoint.

Redis clients are created at startup and stored in app.state so that request-scoped
dependencies can access them without opening new connections per request.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.idempotency import IdempotencyMiddleware
from app.core.rate_limit import RateLimitMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # Short timeouts: RateLimitMiddleware/IdempotencyMiddleware run on every request and must
    # degrade fast (not hang) if Redis is briefly unreachable — see app/core/rate_limit.py.
    app.state.cache_redis = aioredis.from_url(
        settings.redis_url, decode_responses=True, socket_connect_timeout=0.3, socket_timeout=0.3,
    )
    app.state.event_bus_redis = aioredis.from_url(settings.event_bus_redis_url, decode_responses=True)
    yield
    await app.state.cache_redis.aclose()
    await app.state.event_bus_redis.aclose()


app = FastAPI(
    title="VaultCore",
    description="Domain-blind secure artifact vault engine (OneEstateOS Layer 1A)",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Return spec-compliant error envelope (spec §18.1): {"error": {code, message, details}}.

    HTTPException.detail is passed as {"error": {...}} from all _error() helpers — unwrap it
    directly so the response body matches the spec format rather than FastAPI's default
    {"detail": ...} wrapper.
    """
    if isinstance(exc.detail, dict) and "error" in exc.detail:
        return JSONResponse(status_code=exc.status_code, content=exc.detail)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


app.add_middleware(IdempotencyMiddleware)
app.add_middleware(RateLimitMiddleware)  # added last -> runs first, rejects before idempotency lookup

app.include_router(api_router)


@app.get("/healthz", tags=["internal"])
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
