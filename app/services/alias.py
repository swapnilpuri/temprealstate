"""Ingress alias service — CRUD for vc.ingress_alias (spec §5.1)."""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.db.models.artifact import AliasStatus, IngressAlias
from app.db.models.vault import Vault, VaultAuditLog, VaultStatus
from app.events.publisher import EventEnvelope, publish
from app.services.slug import InvalidSlugError, generate_base_slug
from app.core.auth import JWTClaims


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class AliasService:
    def __init__(self, session: AsyncSession, event_bus: Redis) -> None:
        self._session = session
        self._event_bus = event_bus

    async def create_alias(
        self,
        vault: Vault,
        alias_slug: str,
        context_token: str,
        claims: JWTClaims,
    ) -> IngressAlias:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; alias creation not permitted")

        # Validate slug format (same rules as vault slugs — spec §5.1)
        try:
            generate_base_slug(uuid.uuid4(), alias_slug)
        except InvalidSlugError as exc:
            raise _error(400, "INVALID_SLUG_FORMAT", str(exc))

        # Uniqueness check — alias_slug is globally unique (spec §5.1)
        existing = await self._session.scalar(
            select(IngressAlias).where(IngressAlias.alias_slug == alias_slug)
        )
        if existing is not None:
            raise _error(409, "SLUG_ALREADY_EXISTS", f"Alias slug '{alias_slug}' is already registered")

        now = datetime.now(UTC)
        alias = IngressAlias(
            vault_id=vault.vault_id,
            alias_slug=alias_slug,
            context_token=context_token,
            status=AliasStatus.ACTIVE.value,
            created_by=claims.audit_actor_id,
            created_at=now,
        )
        self._session.add(alias)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ALIAS_CREATED",
            event_data={"alias_slug": alias_slug, "context_token": context_token},
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="AliasCreated",
                vault_id=vault.vault_id,
                audit_actor_id=claims.audit_actor_id,
                payload={"alias_id": str(alias.alias_id), "alias_slug": alias_slug},
            ),
            self._event_bus,
        )

        return alias

    async def list_aliases(self, vault_id: uuid.UUID) -> list[IngressAlias]:
        rows = await self._session.scalars(
            select(IngressAlias).where(IngressAlias.vault_id == vault_id)
        )
        return list(rows)

    async def patch_alias(
        self,
        vault: Vault,
        alias_id: uuid.UUID,
        new_status: str,
        claims: JWTClaims,
    ) -> IngressAlias:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; alias update not permitted")

        alias = await self._session.scalar(
            select(IngressAlias).where(
                IngressAlias.alias_id == alias_id,
                IngressAlias.vault_id == vault.vault_id,
            )
        )
        if alias is None:
            raise _error(404, "ALIAS_NOT_FOUND", "Ingress alias not found on this vault")

        if new_status == AliasStatus.ACTIVE.value and alias.status == AliasStatus.INACTIVE.value:
            raise _error(409, "ALIAS_ALREADY_INACTIVE", "Inactive aliases cannot be re-activated (spec §5.1)")

        if new_status == alias.status:
            return alias

        now = datetime.now(UTC)
        alias.status = new_status
        if new_status == AliasStatus.INACTIVE.value:
            alias.deactivated_at = now

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="ALIAS_DEACTIVATED",
            event_data={"alias_id": str(alias_id), "alias_slug": alias.alias_slug},
            occurred_at=now,
        ))

        await self._session.commit()

        return alias

    async def delete_alias(
        self,
        vault: Vault,
        alias_id: uuid.UUID,
        claims: JWTClaims,
    ) -> None:
        alias = await self._session.scalar(
            select(IngressAlias).where(
                IngressAlias.alias_id == alias_id,
                IngressAlias.vault_id == vault.vault_id,
            )
        )
        if alias is None:
            raise _error(404, "ALIAS_NOT_FOUND", "Ingress alias not found on this vault")

        await self._session.delete(alias)
        await self._session.commit()
