"""Trusted sender whitelist CRUD (spec §16, §18.2). Deferred from Phase B/D until Phase E
needed it to close the TRUSTED_SENDER_REMOVED audit gap (spec §14.2) — there was previously no
endpoint that could ever remove a whitelist entry; only the Phase C TRUST SENDER quarantine
disposition could add one.
"""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.artifact import TrustedSenderWhitelist
from app.db.models.vault import Vault, VaultAuditLog, VaultStatus


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class TrustedSenderService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, vault: Vault, sender_pattern: str, claims: JWTClaims) -> TrustedSenderWhitelist:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        existing = await self._session.scalar(
            select(TrustedSenderWhitelist).where(
                TrustedSenderWhitelist.vault_id == vault.vault_id,
                TrustedSenderWhitelist.sender_pattern == sender_pattern,
            )
        )
        if existing is not None:
            return existing

        now = datetime.now(UTC)
        entry = TrustedSenderWhitelist(
            vault_id=vault.vault_id, sender_pattern=sender_pattern, added_by=claims.audit_actor_id, added_at=now,
        )
        self._session.add(entry)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="TRUSTED_SENDER_ADDED",
            event_data={"sender_pattern": sender_pattern},
            occurred_at=now,
        ))

        await self._session.commit()
        return entry

    async def list(self, vault_id: uuid.UUID) -> list[TrustedSenderWhitelist]:
        rows = await self._session.scalars(
            select(TrustedSenderWhitelist).where(TrustedSenderWhitelist.vault_id == vault_id)
        )
        return list(rows)

    async def remove(self, vault: Vault, whitelist_id: uuid.UUID, claims: JWTClaims) -> None:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        entry = await self._session.scalar(
            select(TrustedSenderWhitelist).where(
                TrustedSenderWhitelist.whitelist_id == whitelist_id,
                TrustedSenderWhitelist.vault_id == vault.vault_id,
            )
        )
        if entry is None:
            raise _error(404, "TRUSTED_SENDER_NOT_FOUND", "Trusted sender entry not found on this vault")

        now = datetime.now(UTC)
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="TRUSTED_SENDER_REMOVED",
            event_data={"sender_pattern": entry.sender_pattern},
            occurred_at=now,
        ))

        await self._session.delete(entry)
        await self._session.commit()
