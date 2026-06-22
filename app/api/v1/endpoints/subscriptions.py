"""Subscription management endpoints (spec §4.6).

POST   /v1/vaults/{id}/subscriptions          — Manifest only, vault:subscription-admin + RS256
PATCH  /v1/vaults/{id}/subscriptions/{sub_id} — Manifest only, vault:subscription-admin + RS256
GET    /v1/vaults/{id}/subscriptions          — vault:admin + Gate 2
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.vault import (
    PatchSubscriptionRequest,
    RegisterSubscriptionRequest,
    SubscriptionResponse,
)
from app.core.deps import get_cache_redis, get_event_bus_redis, require_scope, require_vault_scope
from app.core.auth import JWTClaims
from app.db.session import get_session
from app.services.vault import SubscriptionService

router = APIRouter(tags=["subscriptions"])


@router.post("/vaults/{vault_id}/subscriptions", response_model=SubscriptionResponse, status_code=201)
async def register_subscription(
    vault_id: uuid.UUID,
    body: RegisterSubscriptionRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:subscription-admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    """Register an additional subscription on a vault (spec §4.4).

    Manifest-only — requires vault:subscription-admin scope AND RS256 signature over
    {vault_id, subscription_id, authorized_at}.  Gate 2 enforced via require_vault_scope.
    """
    vault, claims = vault_and_claims
    service = SubscriptionService(session, event_bus)
    sub = await service.register_subscription(
        vault=vault,
        subscription_id=body.subscription_id,
        authorized_at_iso=body.authorized_at,
        manifest_signature=body.manifest_signature,
        claims=claims,
        cache_redis=cache_redis,
    )
    return SubscriptionResponse(
        id=sub.id,
        vault_id=sub.vault_id,
        subscription_id=sub.subscription_id,
        authorized_by=sub.authorized_by,
        authorized_at=sub.authorized_at,
        status=sub.status,
        status_changed_at=sub.status_changed_at,
    )


@router.patch(
    "/vaults/{vault_id}/subscriptions/{subscription_id}",
    response_model=SubscriptionResponse,
)
async def update_subscription_status(
    vault_id: uuid.UUID,
    subscription_id: str,
    body: PatchSubscriptionRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:subscription-admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    """Change subscription status (spec §4.5).

    CRITICAL: INACTIVE/REVOKED are access states — vault data is NEVER deleted (spec §4.5).
    """
    vault, claims = vault_and_claims
    service = SubscriptionService(session, event_bus)
    sub = await service.update_subscription_status(
        vault=vault,
        subscription_id=subscription_id,
        new_status=body.status,
        manifest_signature=body.manifest_signature,
        reason_code=body.reason_code,
        claims=claims,
        cache_redis=cache_redis,
    )
    return SubscriptionResponse(
        id=sub.id,
        vault_id=sub.vault_id,
        subscription_id=sub.subscription_id,
        authorized_by=sub.authorized_by,
        authorized_at=sub.authorized_at,
        status=sub.status,
        status_changed_at=sub.status_changed_at,
    )


@router.get("/vaults/{vault_id}/subscriptions", response_model=list[SubscriptionResponse])
async def list_subscriptions(
    vault_id: uuid.UUID,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    """List subscriptions on a vault (spec §4.6). Requires vault:admin scope + Gate 2."""
    vault, _ = vault_and_claims
    service = SubscriptionService(session, event_bus)
    subs = await service.list_subscriptions(vault_id)
    return [
        SubscriptionResponse(
            id=s.id,
            vault_id=s.vault_id,
            subscription_id=s.subscription_id,
            authorized_by=s.authorized_by,
            authorized_at=s.authorized_at,
            status=s.status,
            status_changed_at=s.status_changed_at,
        )
        for s in subs
    ]
