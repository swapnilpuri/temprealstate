"""Audit log query + full vault data export (spec §14, §18.1, §18.2).

Vault SEALED does not block either of these — §3.4 explicitly permits "Audit and telemetry
query. Full vault data export." on a SEALED vault.
"""

import base64
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.access_group import AccessGroup, AccessGroupMembership
from app.db.models.artifact import Artifact, IngressAlias, TrustedSenderWhitelist
from app.db.models.named_grant import NamedUserGrant
from app.db.models.quarantine import QuarantineEvent
from app.db.models.vault import Vault, VaultAuditLog, VaultPartition, VaultSubscription

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 200


def _encode_cursor(occurred_at: datetime, log_id: uuid.UUID) -> str:
    raw = f"{occurred_at.isoformat()}|{log_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    raw = base64.urlsafe_b64decode(cursor.encode()).decode()
    occurred_at_str, log_id_str = raw.split("|", 1)
    return datetime.fromisoformat(occurred_at_str), uuid.UUID(log_id_str)


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def query_audit_log(
        self, vault_id: uuid.UUID, limit: int, cursor: str | None,
    ) -> tuple[list[VaultAuditLog], str | None]:
        limit = max(1, min(limit, _MAX_LIMIT))
        stmt = (
            select(VaultAuditLog)
            .where(VaultAuditLog.vault_id == vault_id)
            .order_by(VaultAuditLog.occurred_at.desc(), VaultAuditLog.log_id.desc())
            .limit(limit + 1)
        )
        if cursor:
            cursor_occurred_at, cursor_log_id = _decode_cursor(cursor)
            stmt = stmt.where(
                tuple_(VaultAuditLog.occurred_at, VaultAuditLog.log_id) < tuple_(cursor_occurred_at, cursor_log_id)
            )

        rows = list(await self._session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = _encode_cursor(last.occurred_at, last.log_id)

        return rows, next_cursor

    async def export_vault(self, vault: Vault, claims: JWTClaims) -> dict[str, Any]:
        """spec §14.2 VAULT_DATA_EXPORTED — "Full vault data export executed."""
        artifacts = list(await self._session.scalars(select(Artifact).where(Artifact.vault_id == vault.vault_id)))
        partitions = list(await self._session.scalars(select(VaultPartition).where(VaultPartition.vault_id == vault.vault_id)))
        subscriptions = list(await self._session.scalars(select(VaultSubscription).where(VaultSubscription.vault_id == vault.vault_id)))
        aliases = list(await self._session.scalars(select(IngressAlias).where(IngressAlias.vault_id == vault.vault_id)))
        trusted_senders = list(await self._session.scalars(select(TrustedSenderWhitelist).where(TrustedSenderWhitelist.vault_id == vault.vault_id)))
        access_groups = list(await self._session.scalars(select(AccessGroup).where(AccessGroup.vault_id == vault.vault_id)))
        group_ids = [g.group_id for g in access_groups]
        memberships = (
            list(await self._session.scalars(select(AccessGroupMembership).where(AccessGroupMembership.group_id.in_(group_ids))))
            if group_ids else []
        )
        named_grants = list(await self._session.scalars(select(NamedUserGrant).where(NamedUserGrant.vault_id == vault.vault_id)))
        quarantine_events = list(await self._session.scalars(select(QuarantineEvent).where(QuarantineEvent.vault_id == vault.vault_id)))
        audit_log = list(await self._session.scalars(
            select(VaultAuditLog).where(VaultAuditLog.vault_id == vault.vault_id).order_by(VaultAuditLog.occurred_at)
        ))

        now = datetime.now(UTC)
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="VAULT_DATA_EXPORTED",
            event_data={"artifact_count": len(artifacts)},
            occurred_at=now,
        ))
        await self._session.commit()

        return {
            "vault": {
                "vault_id": str(vault.vault_id),
                "owner_user_id": str(vault.owner_user_id),
                "anchor_id": str(vault.anchor_id),
                "email_slug": vault.email_slug,
                "url_slug": vault.url_slug,
                "vault_status": vault.vault_status,
                "storage_bytes": vault.storage_bytes,
                "created_at": vault.created_at.isoformat(),
                "consumer_metadata": vault.consumer_metadata,
            },
            "subscriptions": [
                {"subscription_id": s.subscription_id, "status": s.status, "authorized_at": s.authorized_at.isoformat()}
                for s in subscriptions
            ],
            "aliases": [{"alias_id": str(a.alias_id), "alias_slug": a.alias_slug, "status": a.status} for a in aliases],
            "trusted_senders": [{"sender_pattern": t.sender_pattern} for t in trusted_senders],
            "partitions": [
                {"partition_id": str(p.partition_id), "partition_name": p.partition_name, "is_root": p.is_root}
                for p in partitions
            ],
            "access_groups": [
                {
                    "group_id": str(g.group_id),
                    "group_name": g.group_name,
                    "memberships": [
                        {"role_label": m.role_label, "access_level": m.access_level}
                        for m in memberships if m.group_id == g.group_id
                    ],
                }
                for g in access_groups
            ],
            "named_user_grants": [
                {
                    "grant_id": str(g.grant_id),
                    "artifact_id": str(g.artifact_id),
                    "access_level": g.access_level,
                    "revoked_at": g.revoked_at.isoformat() if g.revoked_at else None,
                }
                for g in named_grants
            ],
            "artifacts": [
                {
                    "artifact_id": str(a.artifact_id),
                    "original_filename": a.original_filename,
                    "artifact_status": a.artifact_status,
                    "size_bytes": a.size_bytes,
                    "sha256_hash": a.sha256_hash,
                    "tags": a.tags,
                    "received_at": a.received_at.isoformat(),
                }
                for a in artifacts
            ],
            "quarantine_events": [
                {
                    "event_id": str(q.event_id),
                    "artifact_id": str(q.artifact_id),
                    "decision": q.decision,
                    "quarantine_reason": q.quarantine_reason,
                }
                for q in quarantine_events
            ],
            "audit_log": [
                {
                    "log_id": str(log.log_id),
                    "event_type": log.event_type,
                    "artifact_id": str(log.artifact_id) if log.artifact_id else None,
                    "event_data": log.event_data,
                    "occurred_at": log.occurred_at.isoformat(),
                }
                for log in audit_log
            ],
        }

    async def get_telemetry(self, vault: Vault) -> dict[str, Any]:
        """GET /v1/vaults/{id}/telemetry (spec §18.2, §11)."""
        total = await self._session.scalar(
            select(func.count()).select_from(Artifact).where(Artifact.vault_id == vault.vault_id)
        )
        active = await self._session.scalar(
            select(func.count()).select_from(Artifact).where(
                Artifact.vault_id == vault.vault_id, Artifact.artifact_status == "ACTIVE",
            )
        )
        quarantined = await self._session.scalar(
            select(func.count()).select_from(Artifact).where(
                Artifact.vault_id == vault.vault_id, Artifact.artifact_status == "QUARANTINED",
            )
        )
        return {
            "vault_id": vault.vault_id,
            "storage_bytes": vault.storage_bytes,
            "artifact_count": total or 0,
            "active_artifact_count": active or 0,
            "quarantined_artifact_count": quarantined or 0,
        }
