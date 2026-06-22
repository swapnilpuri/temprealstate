"""FastAPI dependency injection — auth, DB session, Redis clients.

Three-gate authorization model (spec §4.1):
  Gate 1 — JWT validation + scope check (require_scope)
  Gate 2 — subscription_id authorized on vault (require_vault_access)
  Gate 3 — role/access-group/access-level (Phase D)
"""

import uuid
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims, validate_gatekeeper_jwt
from app.db.models.artifact import Artifact
from app.db.models.vault import Vault, VaultSubscription, SubscriptionStatus
from app.db.session import get_session


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


# ---------------------------------------------------------------------------
# Redis dependency — one pool per app instance, stored in app.state at startup
# ---------------------------------------------------------------------------

async def get_cache_redis(request: Request) -> Redis:
    """Yield the JWKS/cache Redis client (REDIS_URL) from app state."""
    return request.app.state.cache_redis


async def get_event_bus_redis(request: Request) -> Redis:
    """Yield the Event Bus Redis Streams client (EVENT_BUS_REDIS_URL) from app state."""
    return request.app.state.event_bus_redis


# ---------------------------------------------------------------------------
# Gate 1 — JWT validation
# ---------------------------------------------------------------------------

async def require_jwt(
    authorization: Annotated[str, Header()],
    redis: Redis = Depends(get_cache_redis),
) -> JWTClaims:
    """Extract and validate GateKeeper JWT; return claims.

    Raises HTTP 401 MISSING_TOKEN if header absent (FastAPI handles the missing-header case
    before this function is reached since `authorization` is required).
    """
    if not authorization.startswith("Bearer "):
        raise _error(401, "MISSING_TOKEN", "Authorization header must be 'Bearer <token>'")
    token = authorization[len("Bearer "):]
    return await validate_gatekeeper_jwt(token, redis)


def require_scope(scope: str):
    """Return a dependency that enforces a specific OAuth scope (Gate 1 step 5)."""
    async def checker(claims: JWTClaims = Depends(require_jwt)) -> JWTClaims:
        if scope not in claims.scopes:
            raise _error(403, "INSUFFICIENT_SCOPE", f"Scope '{scope}' required")
        return claims
    return checker


# ---------------------------------------------------------------------------
# Gate 2 — subscription_id authorized on vault
# Skipped only for POST /v1/vaults (spec §4.1)
# ---------------------------------------------------------------------------

async def require_vault_access(
    vault_id: uuid.UUID,
    claims: JWTClaims = Depends(require_jwt),
    session: AsyncSession = Depends(get_session),
) -> tuple[Vault, JWTClaims]:
    """Gate 2: verify the subscription_id from the JWT is ACTIVE on this vault.

    Returns (vault, claims) for downstream use.
    Raises HTTP 404 if vault not found, HTTP 403 SUBSCRIPTION_NOT_AUTHORIZED if gate fails.
    """
    vault = await session.get(Vault, vault_id)
    if vault is None:
        raise _error(404, "VAULT_NOT_FOUND", "Vault not found")

    if not claims.subscription_id:
        raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "No subscription_id in token")

    sub = await session.scalar(
        select(VaultSubscription).where(
            VaultSubscription.vault_id == vault_id,
            VaultSubscription.subscription_id == claims.subscription_id,
            VaultSubscription.status == SubscriptionStatus.ACTIVE.value,
        )
    )
    if sub is None:
        raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "subscription_id is not authorized on this vault")

    return vault, claims


def require_artifact_scope(scope: str):
    """Combined Gate 1 (scope) + Gate 2 dependency for artifact-keyed endpoints.

    Used by routes shaped /v1/quarantine/{id} and /v1/artifacts/{id}/... where the path
    carries an artifact_id, not a vault_id — vault_id is resolved by looking up the artifact.
    Returns (artifact, vault, claims).
    """
    async def checker(
        artifact_id: uuid.UUID,
        claims: JWTClaims = Depends(require_scope(scope)),
        session: AsyncSession = Depends(get_session),
    ) -> tuple[Artifact, Vault, JWTClaims]:
        artifact = await session.get(Artifact, artifact_id)
        if artifact is None:
            raise _error(404, "ARTIFACT_NOT_FOUND", "Artifact not found")

        vault = await session.get(Vault, artifact.vault_id)
        if vault is None:
            raise _error(404, "VAULT_NOT_FOUND", "Vault not found")

        if not claims.subscription_id:
            raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "No subscription_id in token")

        sub = await session.scalar(
            select(VaultSubscription).where(
                VaultSubscription.vault_id == vault.vault_id,
                VaultSubscription.subscription_id == claims.subscription_id,
                VaultSubscription.status == SubscriptionStatus.ACTIVE.value,
            )
        )
        if sub is None:
            raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "subscription_id is not authorized on this vault")

        return artifact, vault, claims

    return checker


def require_vault_scope(scope: str):
    """Combined Gate 1 (scope) + Gate 2 dependency for vault-scoped endpoints."""
    async def checker(
        vault_id: uuid.UUID,
        claims: JWTClaims = Depends(require_scope(scope)),
        session: AsyncSession = Depends(get_session),
    ) -> tuple[Vault, JWTClaims]:
        vault = await session.get(Vault, vault_id)
        if vault is None:
            raise _error(404, "VAULT_NOT_FOUND", "Vault not found")

        if not claims.subscription_id:
            raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "No subscription_id in token")

        sub = await session.scalar(
            select(VaultSubscription).where(
                VaultSubscription.vault_id == vault_id,
                VaultSubscription.subscription_id == claims.subscription_id,
                VaultSubscription.status == SubscriptionStatus.ACTIVE.value,
            )
        )
        if sub is None:
            raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "subscription_id is not authorized on this vault")

        return vault, claims

    return checker


async def resolve_vault_scope(
    scope: str,
    vault_id: uuid.UUID,
    session: AsyncSession,
    cache_redis: Redis,
    authorization: str | None,
) -> tuple[Vault, JWTClaims]:
    """Direct-call version of require_vault_scope for conditional use inside endpoints.

    Used by endpoints that need to choose between auth methods (e.g. OAuth vs VSUT).
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise _error(401, "MISSING_TOKEN", "Authorization header required for OAuth upload")
    token = authorization[len("Bearer "):]
    claims = await validate_gatekeeper_jwt(token, cache_redis)

    if scope not in claims.scopes:
        raise _error(403, "INSUFFICIENT_SCOPE", f"Scope '{scope}' required")

    vault = await session.get(Vault, vault_id)
    if vault is None:
        raise _error(404, "VAULT_NOT_FOUND", "Vault not found")

    if not claims.subscription_id:
        raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "No subscription_id in token")

    sub = await session.scalar(
        select(VaultSubscription).where(
            VaultSubscription.vault_id == vault_id,
            VaultSubscription.subscription_id == claims.subscription_id,
            VaultSubscription.status == SubscriptionStatus.ACTIVE.value,
        )
    )
    if sub is None:
        raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "subscription_id is not authorized on this vault")

    return vault, claims
