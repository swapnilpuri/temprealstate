"""Vault partition CRUD (spec §9). Root partition is system-created and never deletable; a
partition with artifacts assigned cannot be deleted (spec §9.1 deletion guard rules).
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact
from app.db.models.vault import Vault, VaultAuditLog, VaultPartition, VaultStatus


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class PartitionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_partition(
        self,
        vault: Vault,
        partition_name: str,
        parent_partition_id: uuid.UUID | None,
        consumer_metadata: dict[str, Any] | None,
        claims: JWTClaims,
    ) -> VaultPartition:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        if parent_partition_id is not None:
            parent = await self._session.scalar(
                select(VaultPartition).where(
                    VaultPartition.partition_id == parent_partition_id,
                    VaultPartition.vault_id == vault.vault_id,
                )
            )
            if parent is None:
                raise _error(404, "PARENT_PARTITION_NOT_FOUND", "parent_partition_id not found on this vault")

        existing = await self._session.scalar(
            select(VaultPartition).where(
                VaultPartition.vault_id == vault.vault_id,
                VaultPartition.partition_name == partition_name,
            )
        )
        if existing is not None:
            raise _error(409, "PARTITION_NAME_EXISTS", "A partition with this name already exists on this vault")

        now = datetime.now(UTC)
        partition = VaultPartition(
            vault_id=vault.vault_id,
            partition_name=partition_name,
            parent_partition_id=parent_partition_id,
            is_root=False,
            created_by=claims.audit_actor_id,
            created_at=now,
            consumer_metadata=consumer_metadata,
        )
        self._session.add(partition)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="PARTITION_CREATED",
            event_data={"partition_name": partition_name, "parent_partition_id": str(parent_partition_id) if parent_partition_id else None},
            occurred_at=now,
        ))

        await self._session.commit()
        return partition

    async def list_partitions(self, vault_id: uuid.UUID) -> list[VaultPartition]:
        rows = await self._session.scalars(
            select(VaultPartition).where(VaultPartition.vault_id == vault_id)
        )
        return list(rows)

    async def patch_partition(
        self,
        vault: Vault,
        partition_id: uuid.UUID,
        partition_name: str | None,
        parent_partition_id: uuid.UUID | None,
        consumer_metadata: dict[str, Any] | None,
        claims: JWTClaims,
    ) -> VaultPartition:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        partition = await self._session.scalar(
            select(VaultPartition).where(
                VaultPartition.partition_id == partition_id,
                VaultPartition.vault_id == vault.vault_id,
            )
        )
        if partition is None:
            raise _error(404, "PARTITION_NOT_FOUND", "Partition not found on this vault")

        if parent_partition_id == partition_id:
            raise _error(400, "INVALID_PARENT_PARTITION", "A partition cannot be its own parent")

        if partition_name is not None:
            partition.partition_name = partition_name
        if parent_partition_id is not None:
            partition.parent_partition_id = parent_partition_id
        if consumer_metadata is not None:
            partition.consumer_metadata = consumer_metadata

        await self._session.commit()
        return partition

    async def delete_partition(
        self,
        vault: Vault,
        partition_id: uuid.UUID,
        claims: JWTClaims,
    ) -> None:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        partition = await self._session.scalar(
            select(VaultPartition).where(
                VaultPartition.partition_id == partition_id,
                VaultPartition.vault_id == vault.vault_id,
            )
        )
        if partition is None:
            raise _error(404, "PARTITION_NOT_FOUND", "Partition not found on this vault")

        if partition.is_root:
            raise _error(409, "ROOT_PARTITION_NOT_DELETABLE", "The root partition can never be deleted")

        artifact_count = await self._session.scalar(
            select(Artifact.artifact_id).where(Artifact.partition_id == partition_id).limit(1)
        )
        if artifact_count is not None:
            raise _error(409, "PARTITION_NOT_EMPTY", "Move or delete artifacts before deleting this partition")

        now = datetime.now(UTC)
        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="PARTITION_DELETED",
            event_data={"partition_name": partition.partition_name},
            occurred_at=now,
        ))

        await self._session.delete(partition)
        await self._session.commit()
