"""Ingress alias endpoints (spec §5.1, §18.2).

POST   /v1/vaults/{id}/aliases                — vault:admin
GET    /v1/vaults/{id}/aliases                — vault:read
PATCH  /v1/vaults/{id}/aliases/{alias_id}     — vault:admin
DELETE /v1/vaults/{id}/aliases/{alias_id}     — vault:admin
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.alias import AliasResponse, CreateAliasRequest, PatchAliasRequest
from app.core.auth import JWTClaims
from app.core.deps import get_event_bus_redis, require_vault_scope
from app.db.models.vault import Vault
from app.db.session import get_session
from app.services.alias import AliasService

router = APIRouter(tags=["aliases"])


def _alias_to_response(alias) -> AliasResponse:
    return AliasResponse(
        alias_id=alias.alias_id,
        vault_id=alias.vault_id,
        alias_slug=alias.alias_slug,
        context_token=alias.context_token,
        status=alias.status,
        created_at=alias.created_at,
        deactivated_at=alias.deactivated_at,
    )


@router.post("/vaults/{vault_id}/aliases", response_model=AliasResponse, status_code=201)
async def create_alias(
    body: CreateAliasRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    vault, claims = vault_and_claims
    service = AliasService(session, event_bus)
    alias = await service.create_alias(
        vault=vault,
        alias_slug=body.alias_slug,
        context_token=body.context_token,
        claims=claims,
    )
    return _alias_to_response(alias)


@router.get("/vaults/{vault_id}/aliases", response_model=list[AliasResponse])
async def list_aliases(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    vault, _ = vault_and_claims
    service = AliasService(session, event_bus)
    aliases = await service.list_aliases(vault.vault_id)
    return [_alias_to_response(a) for a in aliases]


@router.patch("/vaults/{vault_id}/aliases/{alias_id}", response_model=AliasResponse)
async def patch_alias(
    alias_id: uuid.UUID,
    body: PatchAliasRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    vault, claims = vault_and_claims
    service = AliasService(session, event_bus)
    alias = await service.patch_alias(
        vault=vault,
        alias_id=alias_id,
        new_status=body.status,
        claims=claims,
    )
    return _alias_to_response(alias)


@router.delete("/vaults/{vault_id}/aliases/{alias_id}", status_code=204)
async def delete_alias(
    alias_id: uuid.UUID,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    vault, claims = vault_and_claims
    service = AliasService(session, event_bus)
    await service.delete_alias(vault=vault, alias_id=alias_id, claims=claims)
