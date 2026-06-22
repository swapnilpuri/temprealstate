"""Artifact egress endpoints (spec §12, §18.2).

GET  /v1/artifacts/{id}/download                  — vault:read
POST /v1/vaults/{id}/artifacts/download-batch     — vault:read
POST /v1/artifacts/{id}/share                     — vault:admin
POST /v1/artifacts/{id}/copy                      — vault:admin
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.artifact import ArtifactResponse
from app.api.v1.schemas.egress import BatchDownloadRequest, CopyArtifactRequest, DownloadResponse, ShareArtifactRequest
from app.core.deps import get_cache_redis, get_event_bus_redis, require_artifact_scope, require_vault_scope
from app.db.models.artifact import Artifact
from app.db.models.vault import SubscriptionStatus, Vault, VaultStatus, VaultSubscription
from app.db.session import get_session
from app.services.egress import EgressService, DOWNLOAD_TTL_SECONDS
from app.services.s3 import S3Service

router = APIRouter(tags=["egress"])


def _error(status: int, code: str, message: str):
    from fastapi import HTTPException
    return HTTPException(status_code=status, detail={"error": {"code": code, "message": message, "details": None}})


def _get_s3() -> S3Service:
    return S3Service()


def _artifact_to_response(artifact: Artifact) -> ArtifactResponse:
    return ArtifactResponse(
        artifact_id=artifact.artifact_id,
        vault_id=artifact.vault_id,
        partition_id=artifact.partition_id,
        access_group_id=artifact.access_group_id,
        ingress_channel=artifact.ingress_channel,
        ingress_context=artifact.ingress_context,
        artifact_status=artifact.artifact_status,
        quarantine_reason=artifact.quarantine_reason,
        original_filename=artifact.original_filename,
        mime_type=artifact.mime_type,
        size_bytes=artifact.size_bytes,
        sha256_hash=artifact.sha256_hash,
        s3_key=artifact.s3_key,
        tags=artifact.tags,
        received_at=artifact.received_at,
        activated_at=artifact.activated_at,
        deleted_at=artifact.deleted_at,
        consumer_metadata=artifact.consumer_metadata,
    )


@router.get("/artifacts/{artifact_id}/download", response_model=DownloadResponse)
async def download_artifact(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = EgressService(session, event_bus, cache_redis, s3)
    url = await service.download(artifact, vault, claims)
    return DownloadResponse(download_url=url, expires_in_seconds=DOWNLOAD_TTL_SECONDS)


@router.post("/vaults/{vault_id}/artifacts/download-batch")
async def batch_download_artifacts(
    body: BatchDownloadRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
    s3: S3Service = Depends(_get_s3),
):
    vault, claims = vault_and_claims
    artifacts = []
    for artifact_id in body.artifact_ids:
        artifact = await session.get(Artifact, artifact_id)
        if artifact is not None and artifact.vault_id == vault.vault_id:
            artifacts.append(artifact)

    service = EgressService(session, event_bus, cache_redis, s3)
    zip_bytes = await service.batch_download(vault, artifacts, claims)
    return Response(content=zip_bytes, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="vault-{vault.vault_id}-batch.zip"',
    })


@router.post("/artifacts/{artifact_id}/share", status_code=202)
async def share_artifact(
    body: ShareArtifactRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    service = EgressService(session, event_bus, cache_redis, s3)
    await service.email_share(artifact, vault, body.target_email, claims)
    return {"status": "queued"}


@router.post("/artifacts/{artifact_id}/copy", response_model=ArtifactResponse, status_code=201)
async def copy_artifact(
    body: CopyArtifactRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
    s3: S3Service = Depends(_get_s3),
):
    artifact, vault, claims = artifact_vault_claims
    target_vault = await session.get(Vault, body.target_vault_id)
    if target_vault is None:
        raise _error(404, "TARGET_VAULT_NOT_FOUND", "Target vault not found")
    if target_vault.vault_status == VaultStatus.SEALED.value:
        raise _error(409, "VAULT_SEALED", "Target vault is sealed; cross-vault copy not permitted")

    # Gate 2 on the TARGET vault too — without this, a caller authorized only on the source
    # vault could inject artifacts into any vault by UUID with no authorization check on it
    # at all (spec §4.1 Gate 2 applies to every vault-scoped operation, source or destination).
    target_sub = await session.scalar(
        select(VaultSubscription).where(
            VaultSubscription.vault_id == target_vault.vault_id,
            VaultSubscription.subscription_id == claims.subscription_id,
            VaultSubscription.status == SubscriptionStatus.ACTIVE.value,
        )
    )
    if target_sub is None:
        raise _error(403, "SUBSCRIPTION_NOT_AUTHORIZED", "subscription_id is not authorized on the target vault")

    service = EgressService(session, event_bus, cache_redis, s3)
    new_artifact = await service.cross_vault_copy(artifact, vault, target_vault, claims)
    return _artifact_to_response(new_artifact)
