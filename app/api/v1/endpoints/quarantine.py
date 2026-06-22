"""Quarantine zone endpoints (spec §8, §18.2).

GET  /v1/vaults/{id}/quarantine            — vault:admin
POST /v1/quarantine/{id}/approve            — vault:admin
POST /v1/quarantine/{id}/reject             — vault:admin
POST /v1/quarantine/{id}/trust-sender       — vault:admin
POST /v1/quarantine/{id}/assign-context     — vault:superadmin
POST /v1/artifacts/{id}/quarantine          — vault:admin (RE-QUARANTINE)
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.quarantine import AssignContextRequest, QuarantinedArtifactResponse
from app.core.deps import get_event_bus_redis, require_artifact_scope, require_vault_scope
from app.db.session import get_session
from app.services.quarantine import QuarantineService
from app.services.s3 import S3Service

router = APIRouter(tags=["quarantine"])


def _get_s3() -> S3Service:
    return S3Service()


def _artifact_to_response(artifact) -> QuarantinedArtifactResponse:
    return QuarantinedArtifactResponse(
        artifact_id=artifact.artifact_id,
        vault_id=artifact.vault_id,
        ingress_channel=artifact.ingress_channel,
        ingress_context=artifact.ingress_context,
        assigned_context=artifact.assigned_context,
        artifact_status=artifact.artifact_status,
        quarantine_reason=artifact.quarantine_reason,
        original_filename=artifact.original_filename,
        mime_type=artifact.mime_type,
        size_bytes=artifact.size_bytes,
        sender_address=artifact.sender_address,
        received_at=artifact.received_at,
        consumer_metadata=artifact.consumer_metadata,
    )


@router.get("/vaults/{vault_id}/quarantine", response_model=list[QuarantinedArtifactResponse])
async def list_quarantine(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    s3: S3Service = Depends(_get_s3),
):
    vault, _ = vault_and_claims
    service = QuarantineService(session, event_bus, s3)
    artifacts = await service.list_quarantined(vault.vault_id)
    return [_artifact_to_response(a) for a in artifacts]


@router.post("/quarantine/{artifact_id}/approve", response_model=QuarantinedArtifactResponse)
async def approve_quarantine(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = QuarantineService(session, event_bus, s3)
    artifact = await service.approve(artifact, vault, claims)
    return _artifact_to_response(artifact)


@router.post("/quarantine/{artifact_id}/reject", response_model=QuarantinedArtifactResponse)
async def reject_quarantine(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = QuarantineService(session, event_bus, s3)
    artifact = await service.reject(artifact, vault, claims)
    return _artifact_to_response(artifact)


@router.post("/quarantine/{artifact_id}/trust-sender", response_model=QuarantinedArtifactResponse)
async def trust_sender(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = QuarantineService(session, event_bus, s3)
    artifact = await service.trust_sender(artifact, vault, claims)
    return _artifact_to_response(artifact)


@router.post("/quarantine/{artifact_id}/assign-context", response_model=QuarantinedArtifactResponse)
async def assign_context(
    body: AssignContextRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:superadmin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = QuarantineService(session, event_bus, s3)
    artifact = await service.assign_context(artifact, vault, body.assigned_context, claims)
    return _artifact_to_response(artifact)


@router.post("/artifacts/{artifact_id}/quarantine", response_model=QuarantinedArtifactResponse)
async def re_quarantine(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = QuarantineService(session, event_bus, s3)
    artifact = await service.re_quarantine(artifact, vault, claims)
    return _artifact_to_response(artifact)
