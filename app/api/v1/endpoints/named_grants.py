"""Named user grant endpoints (spec §17, §18.2).

POST   /v1/artifacts/{id}/grants            — vault:admin
DELETE /v1/artifacts/{id}/grants/{grant_id} — vault:admin
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.named_grant import CreateGrantRequest, GrantResponse
from app.core.deps import get_cache_redis, require_artifact_scope
from app.db.session import get_session
from app.services.named_grant import NamedUserGrantService

router = APIRouter(tags=["named-grants"])


def _to_response(g) -> GrantResponse:
    return GrantResponse(
        grant_id=g.grant_id,
        artifact_id=g.artifact_id,
        vault_id=g.vault_id,
        grantee_audit_actor_id=g.grantee_audit_actor_id,
        access_level=g.access_level,
        granted_by=g.granted_by,
        granted_at=g.granted_at,
        expires_at=g.expires_at,
        revoked_at=g.revoked_at,
        revoked_by=g.revoked_by,
    )


@router.post("/artifacts/{artifact_id}/grants", response_model=GrantResponse, status_code=201)
async def create_grant(
    body: CreateGrantRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    cache_redis: Redis = Depends(get_cache_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = NamedUserGrantService(session, cache_redis)
    grant = await service.create_grant(
        artifact=artifact,
        vault=vault,
        grantee_audit_actor_id=body.grantee_audit_actor_id,
        access_level=body.access_level,
        expires_at=body.expires_at,
        claims=claims,
    )
    return _to_response(grant)


@router.delete("/artifacts/{artifact_id}/grants/{grant_id}", response_model=GrantResponse)
async def revoke_grant(
    grant_id: uuid.UUID,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    cache_redis: Redis = Depends(get_cache_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = NamedUserGrantService(session, cache_redis)
    grant = await service.revoke_grant(grant_id, artifact, vault, claims)
    return _to_response(grant)
