"""Artifact read/write operations beyond ingress (spec §7.2, §9, §10.2, §18.2):
GET (single + tag-filtered list), PATCH (partition/access-group reassignment), tag append,
soft delete. Single-artifact reads apply Gate 3 (spec §10.2) — NONE access returns HTTP 404,
never 403, and never reveals whether the artifact exists.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.access_group import AccessGroup
from app.db.models.artifact import Artifact, ArtifactStatus
from app.db.models.storage_event import ArtifactStorageEvent
from app.db.models.vault import Vault, VaultAuditLog, VaultPartition, VaultStatus
from app.events.publisher import EventEnvelope, publish
from app.services.access_resolution import resolve_access_level


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


_NOT_FOUND = lambda: _error(404, "ARTIFACT_NOT_FOUND", "Artifact not found")  # noqa: E731


class ArtifactService:
    def __init__(self, session: AsyncSession, event_bus: Redis, cache_redis: Redis) -> None:
        self._session = session
        self._event_bus = event_bus
        self._cache_redis = cache_redis

    async def get_artifact(self, artifact: Artifact, claims: JWTClaims) -> Artifact:
        """Gate 3 (spec §10.2). Raises 404 (never 403) if the resolved access_level is NONE."""
        access_level = await resolve_access_level(
            self._session, self._cache_redis, artifact, claims.audit_actor_id, claims.role_label,
        )
        if access_level == "NONE":
            raise _NOT_FOUND()
        return artifact

    async def list_artifacts(
        self, vault_id: uuid.UUID, tags: list[str], claims: JWTClaims,
    ) -> list[Artifact]:
        """Tag filter is AND logic, single-vault scope (spec §7.2). Artifacts the caller has
        NONE access to are silently omitted, not surfaced as an error (spec §10.2)."""
        stmt = select(Artifact).where(Artifact.vault_id == vault_id)
        for tag in tags:
            stmt = stmt.where(Artifact.tags.any(tag))
        rows = list(await self._session.scalars(stmt))

        visible = []
        for artifact in rows:
            access_level = await resolve_access_level(
                self._session, self._cache_redis, artifact, claims.audit_actor_id, claims.role_label,
            )
            if access_level != "NONE":
                visible.append(artifact)
        return visible

    async def patch_artifact(
        self,
        artifact: Artifact,
        vault: Vault,
        partition_id: uuid.UUID | None,
        access_group_id: uuid.UUID | None,
        consumer_metadata: dict[str, Any] | None,
        claims: JWTClaims,
        partition_id_provided: bool,
        access_group_id_provided: bool,
    ) -> Artifact:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        now = datetime.now(UTC)

        if partition_id_provided and partition_id != artifact.partition_id:
            if partition_id is not None:
                partition = await self._session.scalar(
                    select(VaultPartition).where(
                        VaultPartition.partition_id == partition_id,
                        VaultPartition.vault_id == vault.vault_id,
                    )
                )
                if partition is None:
                    raise _error(404, "PARTITION_NOT_FOUND", "partition_id not found on this vault")

            old_partition_id = artifact.partition_id
            artifact.partition_id = partition_id

            self._session.add(VaultAuditLog(
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                event_type="ARTIFACT_PARTITION_MOVED",
                artifact_id=artifact.artifact_id,
                event_data={
                    "from_partition_id": str(old_partition_id) if old_partition_id else None,
                    "to_partition_id": str(partition_id) if partition_id else None,
                },
                occurred_at=now,
            ))

        if access_group_id_provided and access_group_id != artifact.access_group_id:
            if access_group_id is not None:
                group = await self._session.scalar(
                    select(AccessGroup).where(
                        AccessGroup.group_id == access_group_id, AccessGroup.vault_id == vault.vault_id,
                    )
                )
                if group is None:
                    raise _error(404, "ACCESS_GROUP_NOT_FOUND", "access_group_id not found on this vault")
            artifact.access_group_id = access_group_id

        if consumer_metadata is not None:
            artifact.consumer_metadata = consumer_metadata

        await self._session.commit()
        return artifact

    async def append_tag(self, artifact: Artifact, vault: Vault, tag: str, claims: JWTClaims) -> Artifact:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        now = datetime.now(UTC)
        artifact.tags = [*artifact.tags, tag]

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_TAGGED",
            artifact_id=artifact.artifact_id,
            event_data={"tag_added": tag, "tags": artifact.tags},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="ArtifactTagged",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={"artifact_id": str(artifact.artifact_id), "tag_added": tag, "tags": artifact.tags},
            ),
            self._event_bus,
        )

        return artifact

    async def soft_delete(self, artifact: Artifact, vault: Vault, claims: JWTClaims) -> Artifact:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")
        if artifact.artifact_status != ArtifactStatus.ACTIVE.value:
            raise _error(409, "ARTIFACT_NOT_ACTIVE", "Only ACTIVE artifacts can be soft-deleted")

        now = datetime.now(UTC)
        artifact.artifact_status = ArtifactStatus.SOFT_DELETED.value
        artifact.deleted_at = now

        vault.storage_bytes = max(0, vault.storage_bytes - artifact.size_bytes)

        self._session.add(ArtifactStorageEvent(
            vault_id=vault.vault_id,
            artifact_id=artifact.artifact_id,
            bytes_delta=-artifact.size_bytes,
            event_type="SOFT_DELETE",
            occurred_at=now,
        ))

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ARTIFACT_SOFT_DELETED",
            artifact_id=artifact.artifact_id,
            event_data={"size_bytes": artifact.size_bytes},
            occurred_at=now,
        ))

        await self._session.commit()
        return artifact
