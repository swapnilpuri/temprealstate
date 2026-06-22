"""Access group endpoints (spec §10, §18.2).

POST   /v1/vaults/{id}/access-groups                       — vault:admin
GET    /v1/vaults/{id}/access-groups                       — vault:read
PATCH  /v1/vaults/{id}/access-groups/sync-template          — vault:admin
PATCH  /v1/vaults/{id}/access-groups/{group_id}             — vault:admin
DELETE /v1/vaults/{id}/access-groups/{group_id}             — vault:admin
POST   /v1/vaults/{id}/access-groups/{group_id}/members     — vault:admin

NOTE: the sync-template route MUST be registered before the {group_id} routes below — both
share the literal path shape /vaults/{vault_id}/access-groups/{segment}, and FastAPI/Starlette
matches routes in registration order, not by which segment happens to parse as a UUID.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.access_group import (
    AccessGroupMembershipResponse,
    AccessGroupResponse,
    AddMemberRequest,
    CreateAccessGroupRequest,
    PatchAccessGroupRequest,
)
from app.api.v1.schemas.template import SyncTemplateRequest
from app.core.deps import get_cache_redis, get_event_bus_redis, require_vault_scope
from app.db.session import get_session
from app.services.access_group import AccessGroupService
from app.services.template import TemplateService

router = APIRouter(tags=["access-groups"])


@router.patch("/vaults/{vault_id}/access-groups/sync-template", response_model=list[AccessGroupResponse])
async def sync_template(
    body: SyncTemplateRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    vault, claims = vault_and_claims
    service = TemplateService(session)
    groups = await service.sync_template(vault, body.template_id, claims)
    return [
        AccessGroupResponse(
            group_id=g.group_id, vault_id=g.vault_id, group_name=g.group_name,
            source_template_id=g.source_template_id, created_at=g.created_at,
        )
        for g in groups
    ]


def _to_response(g) -> AccessGroupResponse:
    return AccessGroupResponse(
        group_id=g.group_id,
        vault_id=g.vault_id,
        group_name=g.group_name,
        source_template_id=g.source_template_id,
        created_at=g.created_at,
    )


@router.post("/vaults/{vault_id}/access-groups", response_model=AccessGroupResponse, status_code=201)
async def create_access_group(
    body: CreateAccessGroupRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    vault, claims = vault_and_claims
    service = AccessGroupService(session, event_bus, cache_redis)
    group = await service.create_group(vault, body.group_name, claims)
    return _to_response(group)


@router.get("/vaults/{vault_id}/access-groups", response_model=list[AccessGroupResponse])
async def list_access_groups(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    vault, _ = vault_and_claims
    service = AccessGroupService(session, event_bus, cache_redis)
    groups = await service.list_groups(vault.vault_id)
    return [_to_response(g) for g in groups]


@router.patch("/vaults/{vault_id}/access-groups/{group_id}", response_model=AccessGroupResponse)
async def patch_access_group(
    group_id: uuid.UUID,
    body: PatchAccessGroupRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    vault, claims = vault_and_claims
    service = AccessGroupService(session, event_bus, cache_redis)
    group = await service.patch_group(vault, group_id, body.group_name, claims)
    return _to_response(group)


@router.delete("/vaults/{vault_id}/access-groups/{group_id}", status_code=204)
async def delete_access_group(
    group_id: uuid.UUID,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    vault, claims = vault_and_claims
    service = AccessGroupService(session, event_bus, cache_redis)
    await service.delete_group(vault, group_id, claims)


@router.post(
    "/vaults/{vault_id}/access-groups/{group_id}/members",
    response_model=AccessGroupMembershipResponse,
    status_code=201,
)
async def add_access_group_member(
    group_id: uuid.UUID,
    body: AddMemberRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    vault, claims = vault_and_claims
    service = AccessGroupService(session, event_bus, cache_redis)
    membership = await service.add_member(vault, group_id, body.role_label, body.access_level, claims)
    return AccessGroupMembershipResponse(
        membership_id=membership.membership_id,
        group_id=membership.group_id,
        role_label=membership.role_label,
        access_level=membership.access_level,
    )
