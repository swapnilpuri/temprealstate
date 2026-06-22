"""Quarantine disposition service — all five actions (spec §8.1).

APPROVE        vault:admin       QUARANTINED → ACTIVE.  ArtifactApprovedFromQuarantine.
REJECT         vault:admin       QUARANTINED → TOMBSTONE. S3 object permanently deleted. ArtifactRejectedFromQuarantine.
TRUST SENDER   vault:admin       EMAIL_BASE/EMAIL_ALIAS only. Adds to whitelist, then approves current artifact.
ASSIGN CONTEXT vault:superadmin  ingress_context=UNRESOLVED only. One-time write. Does NOT auto-approve.
RE-QUARANTINE  vault:admin       ACTIVE → QUARANTINED. quarantine_reason=CONSUMER_REQUARANTINED.

quarantine_event is strictly append-only (spec §8.2) — every disposition action here INSERTs a
new row; no existing row is ever updated. A PENDING row is written at ingress
(see app/services/ingress.py); a separate APPROVED/REJECTED row is written at decision time.
"""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact, ArtifactStatus, IngressChannel, TrustedSenderWhitelist
from app.db.models.quarantine import QuarantineEvent
from app.db.models.storage_event import ArtifactStorageEvent
from app.db.models.vault import Vault, VaultAuditLog
from app.events.publisher import EventEnvelope, publish
from app.services.s3 import S3Service


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class QuarantineService:
    def __init__(self, session: AsyncSession, event_bus: Redis, s3: S3Service) -> None:
        self._session = session
        self._event_bus = event_bus
        self._s3 = s3

    async def list_quarantined(self, vault_id: uuid.UUID) -> list[Artifact]:
        rows = await self._session.scalars(
            select(Artifact).where(
                Artifact.vault_id == vault_id,
                Artifact.artifact_status == ArtifactStatus.QUARANTINED.value,
            )
        )
        return list(rows)

    # ------------------------------------------------------------------
    # APPROVE
    # ------------------------------------------------------------------

    async def approve(self, artifact: Artifact, vault: Vault, claims: JWTClaims) -> Artifact:
        if artifact.artifact_status != ArtifactStatus.QUARANTINED.value:
            raise _error(409, "ARTIFACT_NOT_QUARANTINED", "Artifact is not currently quarantined")

        if artifact.quarantine_reason == "UNRESOLVED_CONTEXT" and artifact.assigned_context is None:
            raise _error(
                409,
                "ASSIGN_CONTEXT_REQUIRED",
                "ASSIGN CONTEXT must be completed before APPROVE for UNRESOLVED_CONTEXT artifacts",
            )

        now = datetime.now(UTC)
        quarantine_reason = artifact.quarantine_reason

        safe_key = self._s3.safe_key(artifact.vault_id, artifact.artifact_id, artifact.original_filename)
        await self._s3.move_object(artifact.s3_key, safe_key, artifact.mime_type)

        artifact.s3_key = safe_key
        artifact.artifact_status = ArtifactStatus.ACTIVE.value
        artifact.activated_at = now

        # Quarantined artifacts are excluded from storage_bytes (spec §3.1) — this is the
        # first moment this artifact contributes, so it's an UPLOAD storage event (spec §11.1).
        vault.storage_bytes += artifact.size_bytes
        self._session.add(ArtifactStorageEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact.artifact_id,
            bytes_delta=artifact.size_bytes,
            event_type="UPLOAD",
            occurred_at=now,
        ))

        self._session.add(QuarantineEvent(
            artifact_id=artifact.artifact_id,
            vault_id=vault.vault_id,
            quarantine_reason=quarantine_reason,
            sender=artifact.sender_address,
            original_filename=artifact.original_filename,
            decision="APPROVED",
            decided_by=claims.audit_actor_id,
            decided_at=now,
            assigned_context_value=artifact.assigned_context,
        ))

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_QUARANTINE_APPROVED",
            artifact_id=artifact.artifact_id,
            event_data={"quarantine_reason": quarantine_reason},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="ArtifactApprovedFromQuarantine",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(artifact.artifact_id),
                    "effective_ingress_context": artifact.effective_ingress_context,
                    "approved_by": str(claims.audit_actor_id),
                },
            ),
            self._event_bus,
        )

        return artifact

    # ------------------------------------------------------------------
    # REJECT
    # ------------------------------------------------------------------

    async def reject(self, artifact: Artifact, vault: Vault, claims: JWTClaims) -> Artifact:
        if artifact.artifact_status != ArtifactStatus.QUARANTINED.value:
            raise _error(409, "ARTIFACT_NOT_QUARANTINED", "Artifact is not currently quarantined")

        now = datetime.now(UTC)
        quarantine_reason = artifact.quarantine_reason

        await self._s3.delete(artifact.s3_key)
        artifact.artifact_status = ArtifactStatus.TOMBSTONE.value

        # bytes_delta=0 — quarantined artifacts never counted toward storage_bytes (spec §3.1),
        # so rejection has no running-total impact. Logged anyway for billing reconciliation
        # of S3 storage incurred while quarantined (see SPEC_DRIFT_LOG.md).
        self._session.add(ArtifactStorageEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact.artifact_id,
            bytes_delta=0,
            event_type="QUARANTINE_REJECT",
            occurred_at=now,
        ))

        self._session.add(QuarantineEvent(
            artifact_id=artifact.artifact_id,
            vault_id=vault.vault_id,
            quarantine_reason=quarantine_reason,
            sender=artifact.sender_address,
            original_filename=artifact.original_filename,
            decision="REJECTED",
            decided_by=claims.audit_actor_id,
            decided_at=now,
            assigned_context_value=artifact.assigned_context,
        ))

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_QUARANTINE_REJECTED",
            artifact_id=artifact.artifact_id,
            event_data={"quarantine_reason": quarantine_reason},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="ArtifactRejectedFromQuarantine",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(artifact.artifact_id),
                    "rejected_by": str(claims.audit_actor_id),
                },
            ),
            self._event_bus,
        )

        return artifact

    # ------------------------------------------------------------------
    # TRUST SENDER
    # ------------------------------------------------------------------

    async def trust_sender(self, artifact: Artifact, vault: Vault, claims: JWTClaims) -> Artifact:
        if artifact.ingress_channel not in (IngressChannel.EMAIL_BASE.value, IngressChannel.EMAIL_ALIAS.value):
            raise _error(
                409,
                "TRUST_SENDER_NOT_APPLICABLE",
                "TRUST SENDER is only available for EMAIL_BASE or EMAIL_ALIAS ingress",
            )
        if artifact.sender_address is None:
            raise _error(409, "TRUST_SENDER_NOT_APPLICABLE", "Artifact has no sender_address")

        existing = await self._session.scalar(
            select(TrustedSenderWhitelist).where(
                TrustedSenderWhitelist.vault_id == vault.vault_id,
                TrustedSenderWhitelist.sender_pattern == artifact.sender_address,
            )
        )
        now = datetime.now(UTC)
        if existing is None:
            self._session.add(TrustedSenderWhitelist(
                vault_id=vault.vault_id,
                sender_pattern=artifact.sender_address,
                added_by=claims.audit_actor_id,
                added_at=now,
            ))
            self._session.add(VaultAuditLog(
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                event_type="TRUSTED_SENDER_ADDED",
                artifact_id=artifact.artifact_id,
                event_data={"sender_pattern": artifact.sender_address},
                occurred_at=now,
            ))
            await self._session.commit()

        return await self.approve(artifact, vault, claims)

    # ------------------------------------------------------------------
    # ASSIGN CONTEXT
    # ------------------------------------------------------------------

    async def assign_context(
        self,
        artifact: Artifact,
        vault: Vault,
        assigned_context: str,
        claims: JWTClaims,
    ) -> Artifact:
        if artifact.ingress_context != "UNRESOLVED":
            raise _error(
                409,
                "ASSIGN_CONTEXT_NOT_APPLICABLE",
                "ASSIGN CONTEXT only applies to artifacts with ingress_context = UNRESOLVED",
            )
        if artifact.assigned_context is not None:
            raise _error(409, "CONTEXT_ALREADY_ASSIGNED", "assigned_context is a one-time write")

        now = datetime.now(UTC)
        artifact.assigned_context = assigned_context

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_CONTEXT_ASSIGNED",
            artifact_id=artifact.artifact_id,
            event_data={"assigned_context": assigned_context},
            occurred_at=now,
        ))

        await self._session.commit()

        return artifact

    # ------------------------------------------------------------------
    # RE-QUARANTINE
    # ------------------------------------------------------------------

    async def re_quarantine(self, artifact: Artifact, vault: Vault, claims: JWTClaims) -> Artifact:
        if artifact.artifact_status != ArtifactStatus.ACTIVE.value:
            raise _error(409, "ARTIFACT_NOT_ACTIVE", "Only ACTIVE artifacts can be re-quarantined")

        now = datetime.now(UTC)
        quarantine_key = self._s3.quarantine_key(artifact.vault_id, artifact.artifact_id, artifact.original_filename)
        await self._s3.move_object(artifact.s3_key, quarantine_key, artifact.mime_type)

        artifact.s3_key = quarantine_key
        artifact.artifact_status = ArtifactStatus.QUARANTINED.value

        # storage_bytes sums ACTIVE artifacts only (spec §3.1) — this artifact no longer
        # qualifies, so it must be removed from the running total. No storage_event_type fits
        # "re-quarantine" exactly; SOFT_DELETE is reused since it's the only enum value meaning
        # "no longer counted" (see SPEC_DRIFT_LOG.md).
        vault.storage_bytes = max(0, vault.storage_bytes - artifact.size_bytes)
        self._session.add(ArtifactStorageEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact.artifact_id,
            bytes_delta=-artifact.size_bytes,
            event_type="SOFT_DELETE",
            occurred_at=now,
        ))
        artifact.quarantine_reason = "CONSUMER_REQUARANTINED"

        self._session.add(QuarantineEvent(
            artifact_id=artifact.artifact_id,
            vault_id=vault.vault_id,
            quarantine_reason="CONSUMER_REQUARANTINED",
            sender=artifact.sender_address,
            original_filename=artifact.original_filename,
            decision="PENDING",
        ))

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_RE_QUARANTINED",
            artifact_id=artifact.artifact_id,
            event_data={"quarantine_reason": "CONSUMER_REQUARANTINED"},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="ArtifactReQuarantined",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(artifact.artifact_id),
                    "requarantined_by": str(claims.audit_actor_id),
                    "quarantine_reason": "CONSUMER_REQUARANTINED",
                },
            ),
            self._event_bus,
        )

        return artifact
