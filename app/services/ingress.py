"""Artifact ingress service — all six channels converge here (spec §6.1).

Post-gate routing:
  Web OAuth / VSUT / API  → ACTIVE   → ArtifactReceived
  Trusted email sender    → ACTIVE   → ArtifactReceived
  Untrusted email sender  → QUARANTINED (UNTRUSTED_SENDER) → ArtifactQuarantined
  INACTIVE alias hit      → QUARANTINED (ALIAS_INACTIVE)   → ArtifactQuarantined (gate skipped)
  Catchall                → QUARANTINED (UNRESOLVED_CONTEXT) → ArtifactQuarantined (gate skipped)
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact, ArtifactStatus, IngressChannel, TrustedSenderWhitelist
from app.db.models.quarantine import QuarantineEvent
from app.db.models.storage_event import ArtifactStorageEvent
from app.db.models.vault import Vault, VaultAuditLog, VaultStatus
from app.events.publisher import EventEnvelope, publish
from app.services.s3 import S3Service
from app.services.security_gate import ClamAVScanner, GatePassResult, run_security_gate
from app.services.smtp_router import SmtpRouteResult, is_trusted_sender


class IngressService:
    def __init__(
        self,
        session: AsyncSession,
        event_bus: Redis,
        s3: S3Service,
        clamav: ClamAVScanner,
    ) -> None:
        self._session = session
        self._event_bus = event_bus
        self._s3 = s3
        self._clamav = clamav

    # ------------------------------------------------------------------
    # Web / API upload (OAuth or VSUT path — channels WEB_OAUTH, WEB_VSUT, API)
    # ------------------------------------------------------------------

    async def ingest_web_artifact(
        self,
        vault: Vault,
        data: bytes,
        original_filename: str,
        ingress_channel: str,
        context_token: str | None,
        uploader_audit_actor_id: uuid.UUID | None,
        expected_sha256: str | None,
        consumer_metadata: dict[str, Any] | None,
    ) -> Artifact:
        """Ingest via web upload (OAuth or VSUT). Security gate always runs."""
        from fastapi import HTTPException

        gate = await run_security_gate(
            data=data,
            vault_status=vault.vault_status,
            expected_sha256=expected_sha256,
            clamav_scanner=self._clamav,
        )

        artifact_id = uuid.uuid4()
        s3_key = self._s3.safe_key(vault.vault_id, artifact_id, original_filename)
        now = datetime.now(UTC)

        artifact = Artifact(
            artifact_id=artifact_id,
            vault_id=vault.vault_id,
            ingress_channel=ingress_channel,
            ingress_context=context_token,
            artifact_status=ArtifactStatus.ACTIVE.value,
            original_filename=original_filename,
            mime_type=gate.mime_type,
            size_bytes=len(data),
            sha256_hash=gate.sha256_hash,
            s3_key=s3_key,
            uploader_audit_actor_id=uploader_audit_actor_id,
            received_at=now,
            activated_at=now,
            consumer_metadata=consumer_metadata,
        )
        self._session.add(artifact)

        vault.storage_bytes += len(data)
        self._session.add(ArtifactStorageEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact_id,
            bytes_delta=len(data),
            event_type="UPLOAD",
            occurred_at=now,
        ))

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=uploader_audit_actor_id or uuid.UUID(int=0),
            event_type="ARTIFACT_RECEIVED",
            artifact_id=artifact_id,
            event_data={
                "ingress_channel": ingress_channel,
                "original_filename": original_filename,
                "size_bytes": len(data),
                "sha256_hash": gate.sha256_hash,
            },
            occurred_at=now,
        ))

        await self._session.commit()

        # Upload to S3 after commit — if S3 fails, artifact record exists but is inaccessible;
        # operator must retry or clean up. This is preferable to orphaned S3 objects.
        await self._s3.upload(s3_key, data, gate.mime_type)

        await publish(
            EventEnvelope(
                event_type="ArtifactReceived",
                vault_id=vault.vault_id,
                artifact_id=artifact_id,
                audit_actor_id=uploader_audit_actor_id,
                payload={
                    "artifact_id": str(artifact_id),
                    "ingress_channel": ingress_channel,
                    "ingress_context": context_token,
                    "size_bytes": len(data),
                    "mime_type": gate.mime_type,
                    "sha256_hash": gate.sha256_hash,
                },
            ),
            self._event_bus,
        )

        return artifact

    # ------------------------------------------------------------------
    # SMTP ingress (channels EMAIL_BASE, EMAIL_ALIAS)
    # Called by the Phase C SES Lambda handler after routing resolution.
    # ------------------------------------------------------------------

    async def ingest_smtp_artifact(
        self,
        vault: Vault,
        route: SmtpRouteResult,
        data: bytes,
        original_filename: str,
        sender_address: str,
        expected_sha256: str | None = None,
        parent_artifact_id: uuid.UUID | None = None,
    ) -> Artifact:
        """Ingest an email artifact. May skip security gate for quarantine-immediate routes."""
        from fastapi import HTTPException

        ingress_channel = IngressChannel.EMAIL_BASE.value if route.alias_id is None else IngressChannel.EMAIL_ALIAS.value

        if route.quarantine_immediately:
            # INACTIVE alias or catchall — skip security gate, go straight to quarantine (spec §5.3)
            if vault.vault_status == VaultStatus.SEALED.value:
                raise HTTPException(
                    409,
                    {"error": {"code": "VAULT_SEALED", "message": "Vault is sealed", "details": None}},
                )
            mime_type = "application/octet-stream"
            sha256_hash = __import__("hashlib").sha256(data).hexdigest()
            artifact_status = ArtifactStatus.QUARANTINED.value
            quarantine_reason = route.quarantine_reason
        else:
            # Trusted sender check (spec §6.3)
            patterns = await self._get_trusted_patterns(vault.vault_id)
            sender_trusted = is_trusted_sender(sender_address, patterns)

            gate = await run_security_gate(
                data=data,
                vault_status=vault.vault_status,
                expected_sha256=expected_sha256,
                clamav_scanner=self._clamav,
            )
            mime_type = gate.mime_type
            sha256_hash = gate.sha256_hash

            if sender_trusted:
                artifact_status = ArtifactStatus.ACTIVE.value
                quarantine_reason = None
            else:
                artifact_status = ArtifactStatus.QUARANTINED.value
                quarantine_reason = "UNTRUSTED_SENDER"

        artifact_id = uuid.uuid4()
        now = datetime.now(UTC)
        zone = "safe" if artifact_status == ArtifactStatus.ACTIVE.value else "quarantine"
        s3_key = (
            self._s3.safe_key(vault.vault_id, artifact_id, original_filename)
            if zone == "safe"
            else self._s3.quarantine_key(vault.vault_id, artifact_id, original_filename)
        )

        artifact = Artifact(
            artifact_id=artifact_id,
            vault_id=vault.vault_id,
            ingress_channel=ingress_channel,
            ingress_context=route.ingress_context,
            artifact_status=artifact_status,
            quarantine_reason=quarantine_reason,
            original_filename=original_filename,
            mime_type=mime_type,
            size_bytes=len(data),
            sha256_hash=sha256_hash,
            s3_key=s3_key,
            sender_address=sender_address,
            parent_artifact_id=parent_artifact_id,
            received_at=now,
            activated_at=now if artifact_status == ArtifactStatus.ACTIVE.value else None,
        )
        self._session.add(artifact)

        if artifact_status == ArtifactStatus.QUARANTINED.value:
            # Append-only entry row (spec §8.2) — disposition actions in QuarantineService
            # INSERT a separate APPROVED/REJECTED row; this PENDING row is never updated.
            self._session.add(QuarantineEvent(
                artifact_id=artifact_id,
                vault_id=vault.vault_id,
                quarantine_reason=quarantine_reason,
                sender=sender_address,
                original_filename=original_filename,
                decision="PENDING",
            ))
        else:
            # Trusted-sender email lands ACTIVE immediately — counts toward storage_bytes
            # the same as any other immediate-ACTIVE ingestion (spec §11).
            vault.storage_bytes += len(data)
            self._session.add(ArtifactStorageEvent(
                vault_id=vault.vault_id,
                artifact_id=artifact_id,
                bytes_delta=len(data),
                event_type="UPLOAD",
                occurred_at=now,
            ))

        audit_event = "ARTIFACT_RECEIVED" if artifact_status == ArtifactStatus.ACTIVE.value else "ARTIFACT_QUARANTINED"
        # Use a nil UUID as audit_actor_id for email ingress — no GK identity for external senders
        system_actor = uuid.UUID(int=0)
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=system_actor,
            event_type=audit_event,
            artifact_id=artifact_id,
            event_data={
                "ingress_channel": ingress_channel,
                "sender_address": sender_address,
                "quarantine_reason": quarantine_reason,
                "original_filename": original_filename,
            },
            occurred_at=now,
        ))

        await self._session.commit()
        await self._s3.upload(s3_key, data, mime_type)

        if artifact_status == ArtifactStatus.ACTIVE.value:
            await publish(
                EventEnvelope(
                    event_type="ArtifactReceived",
                    vault_id=vault.vault_id,
                    artifact_id=artifact_id,
                    payload={
                        "artifact_id": str(artifact_id),
                        "ingress_channel": ingress_channel,
                        "ingress_context": route.ingress_context,
                        "size_bytes": len(data),
                        "mime_type": mime_type,
                        "sha256_hash": sha256_hash,
                    },
                ),
                self._event_bus,
            )
        else:
            await publish(
                EventEnvelope(
                    event_type="ArtifactQuarantined",
                    vault_id=vault.vault_id,
                    artifact_id=artifact_id,
                    payload={
                        "artifact_id": str(artifact_id),
                        "ingress_channel": ingress_channel,
                        "sender_address": sender_address,
                        "quarantine_reason": quarantine_reason,
                    },
                ),
                self._event_bus,
            )

        return artifact

    async def _get_trusted_patterns(self, vault_id: uuid.UUID) -> list[str]:
        rows = await self._session.scalars(
            select(TrustedSenderWhitelist).where(TrustedSenderWhitelist.vault_id == vault_id)
        )
        return [r.sender_pattern for r in rows]
