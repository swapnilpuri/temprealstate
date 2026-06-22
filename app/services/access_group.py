"""Vault-level access group CRUD + membership management (spec §10.1, §10.2, §18.2).

Deleting an access group does not require an emptiness guard (unlike partitions) — artifact
rows with access_group_id pointing at the deleted group fall back to NULL (FK ON DELETE SET
NULL), which spec §7.1 defines as "Unassigned = Unclassified catch-all group".
"""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.access_group import AccessGroup, AccessGroupMembership
from app.db.models.vault import Vault, VaultAuditLog, VaultStatus
from app.events.publisher import EventEnvelope, publish
from app.services.access_resolution import invalidate_vault_access_cache


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class AccessGroupService:
    def __init__(self, session: AsyncSession, event_bus: Redis, cache_redis: Redis) -> None:
        self._session = session
        self._event_bus = event_bus
        self._cache_redis = cache_redis

    async def create_group(self, vault: Vault, group_name: str, claims: JWTClaims) -> AccessGroup:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        existing = await self._session.scalar(
            select(AccessGroup).where(AccessGroup.vault_id == vault.vault_id, AccessGroup.group_name == group_name)
        )
        if existing is not None:
            raise _error(409, "ACCESS_GROUP_NAME_EXISTS", "A group with this name already exists on this vault")

        now = datetime.now(UTC)
        group = AccessGroup(vault_id=vault.vault_id, group_name=group_name, created_by=claims.audit_actor_id, created_at=now)
        self._session.add(group)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ACCESS_GROUP_CREATED",
            event_data={"group_name": group_name},
            occurred_at=now,
        ))

        await self._session.commit()
        return group

    async def list_groups(self, vault_id: uuid.UUID) -> list[AccessGroup]:
        rows = await self._session.scalars(select(AccessGroup).where(AccessGroup.vault_id == vault_id))
        return list(rows)

    async def patch_group(self, vault: Vault, group_id: uuid.UUID, group_name: str, claims: JWTClaims) -> AccessGroup:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        group = await self._get_group(vault.vault_id, group_id)
        group.group_name = group_name
        if group.source_template_id is not None:
            group.template_sync_status = "DRIFTED"

        await self._record_modification(vault, group_id, "RENAMED", claims)
        return group

    async def delete_group(self, vault: Vault, group_id: uuid.UUID, claims: JWTClaims) -> None:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        group = await self._get_group(vault.vault_id, group_id)
        await self._session.delete(group)

        await self._record_modification(vault, group_id, "DELETED", claims)

    async def add_member(
        self, vault: Vault, group_id: uuid.UUID, role_label: str, access_level: str, claims: JWTClaims,
    ) -> AccessGroupMembership:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        group = await self._get_group(vault.vault_id, group_id)

        membership = await self._session.scalar(
            select(AccessGroupMembership).where(
                AccessGroupMembership.group_id == group_id,
                AccessGroupMembership.role_label == role_label,
            )
        )
        if membership is None:
            membership = AccessGroupMembership(group_id=group_id, role_label=role_label, access_level=access_level)
            self._session.add(membership)
        else:
            membership.access_level = access_level

        if group.source_template_id is not None:
            group.template_sync_status = "DRIFTED"

        await self._record_modification(vault, group_id, "MEMBERSHIP_CHANGED", claims)
        return membership

    async def _get_group(self, vault_id: uuid.UUID, group_id: uuid.UUID) -> AccessGroup:
        group = await self._session.scalar(
            select(AccessGroup).where(AccessGroup.group_id == group_id, AccessGroup.vault_id == vault_id)
        )
        if group is None:
            raise _error(404, "ACCESS_GROUP_NOT_FOUND", "Access group not found on this vault")
        return group

    async def _record_modification(
        self, vault: Vault, group_id: uuid.UUID, modification_type: str, claims: JWTClaims,
    ) -> None:
        now = datetime.now(UTC)
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ACCESS_GROUP_MODIFIED",
            event_data={"group_id": str(group_id), "modification_type": modification_type},
            occurred_at=now,
        ))

        await self._session.commit()

        # Cache invalidated on ACCESS_GROUP_MODIFIED (spec §10.2) — do this before publishing
        # the event so a consumer reacting to the event always sees fresh resolution results.
        await invalidate_vault_access_cache(vault.vault_id, self._cache_redis)

        await publish(
            EventEnvelope(
                event_type="AccessGroupModified",
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "vault_id": str(vault.vault_id),
                    "group_id": str(group_id),
                    "modification_type": modification_type,
                },
            ),
            self._event_bus,
        )
