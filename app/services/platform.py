"""Management Portal platform:read endpoints (spec §10.7, §18.2). Never reachable by any
consumer-app credential — GateKeeper never issues platform:read to a consumer app (Principle 07);
VaultCore's only obligation here is to gate every method below behind that scope and nothing else.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.vault import Vault, VaultStatus


class PlatformService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_vaults(self, limit: int, cursor: uuid.UUID | None) -> tuple[list[Vault], uuid.UUID | None]:
        limit = max(1, min(limit, 200))
        stmt = select(Vault).order_by(Vault.vault_id).limit(limit + 1)
        if cursor:
            stmt = stmt.where(Vault.vault_id > cursor)

        rows = list(await self._session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = rows[-1].vault_id
        return rows, next_cursor

    async def metrics(self) -> dict:
        total_vaults = await self._session.scalar(select(func.count()).select_from(Vault))
        sealed_vaults = await self._session.scalar(
            select(func.count()).select_from(Vault).where(Vault.vault_status == VaultStatus.SEALED.value)
        )
        total_storage_bytes = await self._session.scalar(select(func.coalesce(func.sum(Vault.storage_bytes), 0)))
        return {
            "total_vaults": total_vaults or 0,
            "sealed_vaults": sealed_vaults or 0,
            "operational_vaults": (total_vaults or 0) - (sealed_vaults or 0),
            "total_storage_bytes": total_storage_bytes or 0,
        }

    async def list_users(self) -> list[dict]:
        """spec §18.2 "user registry". VaultCore stores no real user_ids (Principle 05) — this
        returns distinct pseudonymous owner_user_id values with their vault counts, not PII."""
        rows = await self._session.execute(
            select(Vault.owner_user_id, func.count(Vault.vault_id)).group_by(Vault.owner_user_id)
        )
        return [{"owner_user_id": str(owner_user_id), "vault_count": count} for owner_user_id, count in rows]
