"""Vault partition endpoints (spec §9, §18.2).

POST   /v1/vaults/{id}/partitions               — vault:write
GET    /v1/vaults/{id}/partitions               — vault:read
PATCH  /v1/vaults/{id}/partitions/{partition_id} — vault:write
DELETE /v1/vaults/{id}/partitions/{partition_id} — vault:admin
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.partition import CreatePartitionRequest, PartitionResponse, PatchPartitionRequest
from app.core.deps import require_vault_scope
from app.db.session import get_session
from app.services.partition import PartitionService

router = APIRouter(tags=["partitions"])


def _to_response(p) -> PartitionResponse:
    return PartitionResponse(
        partition_id=p.partition_id,
        vault_id=p.vault_id,
        partition_name=p.partition_name,
        parent_partition_id=p.parent_partition_id,
        is_root=p.is_root,
        created_at=p.created_at,
        consumer_metadata=p.consumer_metadata,
    )


@router.post("/vaults/{vault_id}/partitions", response_model=PartitionResponse, status_code=201)
async def create_partition(
    body: CreatePartitionRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:write"))],
    session: AsyncSession = Depends(get_session),
):
    vault, claims = vault_and_claims
    service = PartitionService(session)
    partition = await service.create_partition(
        vault=vault,
        partition_name=body.partition_name,
        parent_partition_id=body.parent_partition_id,
        consumer_metadata=body.consumer_metadata,
        claims=claims,
    )
    return _to_response(partition)


@router.get("/vaults/{vault_id}/partitions", response_model=list[PartitionResponse])
async def list_partitions(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
):
    vault, _ = vault_and_claims
    service = PartitionService(session)
    partitions = await service.list_partitions(vault.vault_id)
    return [_to_response(p) for p in partitions]


@router.patch("/vaults/{vault_id}/partitions/{partition_id}", response_model=PartitionResponse)
async def patch_partition(
    partition_id: uuid.UUID,
    body: PatchPartitionRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:write"))],
    session: AsyncSession = Depends(get_session),
):
    vault, claims = vault_and_claims
    service = PartitionService(session)
    partition = await service.patch_partition(
        vault=vault,
        partition_id=partition_id,
        partition_name=body.partition_name,
        parent_partition_id=body.parent_partition_id,
        consumer_metadata=body.consumer_metadata,
        claims=claims,
    )
    return _to_response(partition)


@router.delete("/vaults/{vault_id}/partitions/{partition_id}", status_code=204)
async def delete_partition(
    partition_id: uuid.UUID,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    vault, claims = vault_and_claims
    service = PartitionService(session)
    await service.delete_partition(vault=vault, partition_id=partition_id, claims=claims)
