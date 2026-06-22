"""Artifact ingress endpoint — POST /v1/vaults/{id}/artifacts (spec §6.1, §18.2).

Two upload paths share one endpoint:
  OAuth path  — Authorization: Bearer {oauth_token} with vault:write scope
  VSUT path   — X-VSUT-Token: {vsut_token} header (no OAuth bearer required)

The security gate (spec §6.2) runs synchronously on BOTH paths before any artifact
record is written (Principle 04 — no deferred enforcement path, ever).
"""

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.artifact import AppendTagRequest, ArtifactResponse, PatchArtifactRequest
from app.core.config import settings
from app.core.deps import get_cache_redis, get_event_bus_redis, require_artifact_scope, require_vault_scope, resolve_vault_scope
from app.db.models.vault import Vault
from app.db.session import get_session
from app.services.artifact import ArtifactService
from app.services.ingress import IngressService
from app.services.s3 import S3Service
from app.services.security_gate import ClamAVScanner
from app.services.vsut import validate_vsut

router = APIRouter(tags=["artifacts"])


def _get_clamav() -> ClamAVScanner:
    return ClamAVScanner(settings.clamd_host, settings.clamd_port)


def _get_s3() -> S3Service:
    return S3Service()


def _artifact_to_response(artifact) -> ArtifactResponse:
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


@router.post("/vaults/{vault_id}/artifacts", response_model=ArtifactResponse, status_code=201)
async def ingest_artifact(
    vault_id: uuid.UUID,
    file: UploadFile = File(...),
    context_token: str | None = Form(None),
    sha256_hash: str | None = Form(None),
    ingress_channel: str = Form("API"),
    consumer_metadata: str | None = Form(None),  # JSON-encoded string
    authorization: str | None = Header(None),
    x_vsut_token: str | None = Header(None, alias="X-VSUT-Token"),
    session: AsyncSession = Depends(get_session),
    cache_redis: Redis = Depends(get_cache_redis),
    event_bus: Redis = Depends(get_event_bus_redis),
    clamav: ClamAVScanner = Depends(_get_clamav),
    s3: S3Service = Depends(_get_s3),
):
    """Ingest an artifact via web or API upload.

    VSUT path (X-VSUT-Token header): 7-step token validation per spec §6.4. The
    context_token is extracted from the VSUT claims — request body context_token ignored.

    OAuth path (Authorization: Bearer): Gate 1 (JWT + vault:write scope) + Gate 2
    (subscription_id authorized on vault). context_token from request body.

    Security gate runs on both paths (spec §6.2, Principle 04).
    """
    if x_vsut_token is None and authorization is None:
        raise HTTPException(
            401,
            {"error": {"code": "MISSING_TOKEN", "message": "Provide Authorization: Bearer token or X-VSUT-Token header", "details": None}},
        )

    data = await file.read()
    original_filename = file.filename or "upload"

    parsed_metadata = None
    if consumer_metadata:
        try:
            parsed_metadata = json.loads(consumer_metadata)
        except (ValueError, TypeError):
            raise HTTPException(
                400,
                {"error": {"code": "INVALID_CONSUMER_METADATA", "message": "consumer_metadata must be valid JSON", "details": None}},
            )

    service = IngressService(session, event_bus, s3, clamav)

    if x_vsut_token is not None:
        # VSUT path — spec §6.4 (all 7 steps handled by validate_vsut)
        vsut = await validate_vsut(x_vsut_token, vault_id, cache_redis)
        vault = await session.get(Vault, vault_id)
        if vault is None:
            raise HTTPException(
                404,
                {"error": {"code": "VAULT_NOT_FOUND", "message": "Vault not found", "details": None}},
            )
        artifact = await service.ingest_web_artifact(
            vault=vault,
            data=data,
            original_filename=original_filename,
            ingress_channel="WEB_VSUT",
            context_token=vsut.context_token,  # REQUIRED — from VSUT claims (spec §6.4 step 7)
            uploader_audit_actor_id=vsut.audit_actor_id,
            expected_sha256=sha256_hash,
            consumer_metadata=parsed_metadata,
        )
    else:
        # OAuth path — Gate 1 + Gate 2
        vault, claims = await resolve_vault_scope("vault:write", vault_id, session, cache_redis, authorization)
        channel = ingress_channel if ingress_channel in ("WEB_OAUTH", "API") else "API"
        artifact = await service.ingest_web_artifact(
            vault=vault,
            data=data,
            original_filename=original_filename,
            ingress_channel=channel,
            context_token=context_token,
            uploader_audit_actor_id=claims.audit_actor_id,
            expected_sha256=sha256_hash,
            consumer_metadata=parsed_metadata,
        )

    return _artifact_to_response(artifact)


# ---------------------------------------------------------------------------
# Read/write (spec §7.2, §9, §10.2, §18.2) — Phase D
# ---------------------------------------------------------------------------

@router.get("/vaults/{vault_id}/artifacts", response_model=list[ArtifactResponse])
async def list_artifacts(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    tag: Annotated[list[str], Query()] = [],  # noqa: B006 — FastAPI Query default, never mutated
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    """?tag=X&tag=Y — AND logic, single-vault scope (spec §7.2)."""
    vault, claims = vault_and_claims
    service = ArtifactService(session, event_bus, cache_redis)
    artifacts = await service.list_artifacts(vault.vault_id, tag, claims)
    return [_artifact_to_response(a) for a in artifacts]


@router.get("/artifacts/{artifact_id}", response_model=ArtifactResponse)
async def get_artifact(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = ArtifactService(session, event_bus, cache_redis)
    artifact = await service.get_artifact(artifact, claims)
    return _artifact_to_response(artifact)


@router.patch("/artifacts/{artifact_id}", response_model=ArtifactResponse)
async def patch_artifact(
    body: PatchArtifactRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:write"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    artifact, vault, claims = artifact_vault_claims
    fields_set = body.model_fields_set
    service = ArtifactService(session, event_bus, cache_redis)
    artifact = await service.patch_artifact(
        artifact=artifact,
        vault=vault,
        partition_id=body.partition_id,
        access_group_id=body.access_group_id,
        consumer_metadata=body.consumer_metadata,
        claims=claims,
        partition_id_provided="partition_id" in fields_set,
        access_group_id_provided="access_group_id" in fields_set,
    )
    return _artifact_to_response(artifact)


@router.post("/artifacts/{artifact_id}/tags", response_model=ArtifactResponse, status_code=201)
async def append_tag(
    body: AppendTagRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:write"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = ArtifactService(session, event_bus, cache_redis)
    artifact = await service.append_tag(artifact, vault, body.tag, claims)
    return _artifact_to_response(artifact)


@router.delete("/artifacts/{artifact_id}", response_model=ArtifactResponse)
async def delete_artifact(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:write"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
    cache_redis: Redis = Depends(get_cache_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = ArtifactService(session, event_bus, cache_redis)
    artifact = await service.soft_delete(artifact, vault, claims)
    return _artifact_to_response(artifact)
