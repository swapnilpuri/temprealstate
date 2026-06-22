"""Artifact egress (spec §12): single download, batch download, email share, cross-vault copy.

CRITICAL (spec §12.1): vc.egress_event is written BEFORE the egress operation executes — if the
write fails, the operation does not proceed. Each method below commits the egress_event (+ audit
row) first, then performs the actual S3/email/copy work, then publishes the post-commit event.

All single-artifact operations apply Gate 3 (spec §10.2) — NONE access returns HTTP 404, never
403, same as GET /v1/artifacts/{id}.
"""

import io
import uuid
import zipfile
from datetime import UTC, datetime

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact, ArtifactStatus, IngressChannel
from app.db.models.egress_event import EgressEvent
from app.db.models.storage_event import ArtifactStorageEvent
from app.db.models.vault import Vault, VaultAuditLog
from app.events.publisher import EventEnvelope, publish
from app.services.access_resolution import resolve_access_level
from app.services.s3 import S3Service

DOWNLOAD_TTL_SECONDS = 900  # 15 minutes (spec §12)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class EgressService:
    def __init__(self, session: AsyncSession, event_bus: Redis, cache_redis: Redis, s3: S3Service) -> None:
        self._session = session
        self._event_bus = event_bus
        self._cache_redis = cache_redis
        self._s3 = s3

    async def _check_gate3(self, artifact: Artifact, claims: JWTClaims) -> None:
        access_level = await resolve_access_level(
            self._session, self._cache_redis, artifact, claims.audit_actor_id, claims.role_label,
        )
        if access_level == "NONE":
            raise _error(404, "ARTIFACT_NOT_FOUND", "Artifact not found")

    # ------------------------------------------------------------------
    # Single download — GET /v1/artifacts/{id}/download
    # ------------------------------------------------------------------

    async def download(self, artifact: Artifact, vault: Vault, claims: JWTClaims) -> str:
        await self._check_gate3(artifact, claims)

        now = datetime.now(UTC)
        self._session.add(EgressEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact.artifact_id,
            user_id=claims.audit_actor_id,
            operation_type="DOWNLOAD",
            occurred_at=now,
        ))
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_DOWNLOADED",
            artifact_id=artifact.artifact_id,
            event_data={"original_filename": artifact.original_filename},
            occurred_at=now,
        ))
        await self._session.commit()

        url = await self._s3.generate_presigned_url(artifact.s3_key, DOWNLOAD_TTL_SECONDS)

        await publish(
            EventEnvelope(
                event_type="ArtifactEgressed",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(artifact.artifact_id),
                    "operation_type": "DOWNLOAD",
                    "egressed_by": str(claims.audit_actor_id),
                },
            ),
            self._event_bus,
        )
        return url

    # ------------------------------------------------------------------
    # Batch download — POST /v1/vaults/{id}/artifacts/download-batch
    # ------------------------------------------------------------------

    async def batch_download(
        self, vault: Vault, artifacts: list[Artifact], claims: JWTClaims,
    ) -> bytes:
        """Returns a ZIP archive. Artifacts the caller has NONE access to are silently omitted
        (spec §10.2), not surfaced as an error — same philosophy as GET /v1/vaults/{id}/artifacts."""
        accessible: list[Artifact] = []
        for artifact in artifacts:
            access_level = await resolve_access_level(
                self._session, self._cache_redis, artifact, claims.audit_actor_id, claims.role_label,
            )
            if access_level != "NONE":
                accessible.append(artifact)

        if not accessible:
            raise _error(404, "NO_ACCESSIBLE_ARTIFACTS", "No accessible artifacts in this batch")

        now = datetime.now(UTC)
        for artifact in accessible:
            self._session.add(EgressEvent(
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                user_id=claims.audit_actor_id,
                operation_type="BATCH_DOWNLOAD",
                occurred_at=now,
            ))
            self._session.add(VaultAuditLog(
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                event_type="ARTIFACT_BATCH_DOWNLOADED",
                artifact_id=artifact.artifact_id,
                event_data={"original_filename": artifact.original_filename},
                occurred_at=now,
            ))
        await self._session.commit()

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for artifact in accessible:
                data = await self._s3.download(artifact.s3_key)
                zf.writestr(f"{artifact.artifact_id}_{artifact.original_filename}", data)

        for artifact in accessible:
            await publish(
                EventEnvelope(
                    event_type="ArtifactEgressed",
                    vault_id=vault.vault_id,
                    artifact_id=artifact.artifact_id,
                    audit_actor_id=claims.audit_actor_id,
                    payload={
                        "artifact_id": str(artifact.artifact_id),
                        "operation_type": "BATCH_DOWNLOAD",
                        "egressed_by": str(claims.audit_actor_id),
                    },
                ),
                self._event_bus,
            )

        return buffer.getvalue()

    # ------------------------------------------------------------------
    # Email share — POST /v1/artifacts/{id}/share
    # ------------------------------------------------------------------

    async def email_share(
        self, artifact: Artifact, vault: Vault, target_email: str, claims: JWTClaims,
    ) -> None:
        await self._check_gate3(artifact, claims)

        now = datetime.now(UTC)
        self._session.add(EgressEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact.artifact_id,
            user_id=claims.audit_actor_id,
            operation_type="EMAIL_SHARE",
            target_email=target_email,
            occurred_at=now,
        ))
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_EMAIL_SHARED",
            artifact_id=artifact.artifact_id,
            event_data={"target_email": target_email},
            occurred_at=now,
        ))
        await self._session.commit()

        url = await self._s3.generate_presigned_url(artifact.s3_key, DOWNLOAD_TTL_SECONDS)
        await self._send_share_email(target_email, artifact.original_filename, url)

        await publish(
            EventEnvelope(
                event_type="ArtifactEgressed",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(artifact.artifact_id),
                    "operation_type": "EMAIL_SHARE",
                    "egressed_by": str(claims.audit_actor_id),
                },
            ),
            self._event_bus,
        )

    async def _send_share_email(self, target_email: str, filename: str, url: str) -> None:
        """Sends via AWS SES. Consumer app is responsible for its own SES configuration/identity
        verification (spec §12 — "Consumer responsible for SES config"); this just sends the
        platform-side notification email containing the pre-signed link."""
        import asyncio
        import boto3
        from app.core.config import settings

        client = boto3.client("ses", region_name=settings.aws_region)
        await asyncio.to_thread(
            client.send_email,
            Source=settings.platform_share_email_sender,
            Destination={"ToAddresses": [target_email]},
            Message={
                "Subject": {"Data": f"Shared artifact: {filename}"},
                "Body": {"Text": {"Data": f"A file has been shared with you: {filename}\n\n{url}"}},
            },
        )

    # ------------------------------------------------------------------
    # Cross-vault copy — POST /v1/artifacts/{id}/copy
    # ------------------------------------------------------------------

    async def cross_vault_copy(
        self,
        source_artifact: Artifact,
        source_vault: Vault,
        target_vault: Vault,
        claims: JWTClaims,
    ) -> Artifact:
        await self._check_gate3(source_artifact, claims)

        now = datetime.now(UTC)
        self._session.add(EgressEvent(
            vault_id=source_vault.vault_id,
            artifact_id=source_artifact.artifact_id,
            user_id=claims.audit_actor_id,
            operation_type="CROSS_VAULT_COPY",
            target_vault_id=target_vault.vault_id,
            occurred_at=now,
        ))
        self._session.add(VaultAuditLog(
            vault_id=source_vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_CROSS_VAULT_COPIED",
            artifact_id=source_artifact.artifact_id,
            event_data={"target_vault_id": str(target_vault.vault_id)},
            occurred_at=now,
        ))
        await self._session.commit()

        new_artifact_id = uuid.uuid4()
        new_s3_key = self._s3.safe_key(target_vault.vault_id, new_artifact_id, source_artifact.original_filename)
        await self._s3.copy_object(source_artifact.s3_key, new_s3_key, source_artifact.mime_type)

        new_artifact = Artifact(
            artifact_id=new_artifact_id,
            vault_id=target_vault.vault_id,
            ingress_channel=IngressChannel.CROSS_VAULT.value,
            artifact_status=ArtifactStatus.ACTIVE.value,
            original_filename=source_artifact.original_filename,
            mime_type=source_artifact.mime_type,
            size_bytes=source_artifact.size_bytes,
            sha256_hash=source_artifact.sha256_hash,
            s3_key=new_s3_key,
            source_vault_id=source_vault.vault_id,
            source_artifact_id=source_artifact.artifact_id,
            received_at=now,
            activated_at=now,
        )
        self._session.add(new_artifact)

        target_vault.storage_bytes += source_artifact.size_bytes
        self._session.add(ArtifactStorageEvent(
            vault_id=target_vault.vault_id,
            artifact_id=new_artifact_id,
            bytes_delta=source_artifact.size_bytes,
            event_type="UPLOAD",
            occurred_at=now,
        ))
        self._session.add(VaultAuditLog(
            vault_id=target_vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_RECEIVED",
            artifact_id=new_artifact_id,
            event_data={
                "ingress_channel": IngressChannel.CROSS_VAULT.value,
                "source_vault_id": str(source_vault.vault_id),
                "source_artifact_id": str(source_artifact.artifact_id),
            },
            occurred_at=now,
        ))
        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="ArtifactEgressed",
                vault_id=source_vault.vault_id,
                artifact_id=source_artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(source_artifact.artifact_id),
                    "operation_type": "CROSS_VAULT_COPY",
                    "egressed_by": str(claims.audit_actor_id),
                },
            ),
            self._event_bus,
        )
        await publish(
            EventEnvelope(
                event_type="ArtifactReceived",
                vault_id=target_vault.vault_id,
                artifact_id=new_artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(new_artifact_id),
                    "ingress_channel": IngressChannel.CROSS_VAULT.value,
                    "size_bytes": source_artifact.size_bytes,
                    "mime_type": source_artifact.mime_type,
                    "sha256_hash": source_artifact.sha256_hash,
                },
            ),
            self._event_bus,
        )

        return new_artifact
