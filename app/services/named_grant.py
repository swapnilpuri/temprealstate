"""Named user grant CRUD (spec §17). Maximum 90 days from granted_at — enforced here, not just
documented, since this is a non-negotiable per spec §17 ("No permanent grants via this mechanism").
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact
from app.db.models.named_grant import NamedUserGrant
from app.db.models.vault import Vault, VaultAuditLog, VaultStatus
from app.services.access_resolution import invalidate_vault_access_cache

_MAX_GRANT_DURATION = timedelta(days=90)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class NamedUserGrantService:
    def __init__(self, session: AsyncSession, cache_redis: Redis) -> None:
        self._session = session
        self._cache_redis = cache_redis

    async def create_grant(
        self,
        artifact: Artifact,
        vault: Vault,
        grantee_audit_actor_id: uuid.UUID,
        access_level: str,
        expires_at: datetime,
        claims: JWTClaims,
    ) -> NamedUserGrant:
        if vault.vault_status == VaultStatus.SEALED.value:
            raise _error(409, "VAULT_SEALED", "Vault is sealed; no writes permitted")

        now = datetime.now(UTC)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            raise _error(400, "INVALID_EXPIRY", "expires_at must be in the future")
        if expires_at - now > _MAX_GRANT_DURATION:
            raise _error(400, "GRANT_DURATION_EXCEEDED", "Named user grants cannot exceed 90 days (spec §17)")

        grant = NamedUserGrant(
            artifact_id=artifact.artifact_id,
            vault_id=vault.vault_id,
            grantee_audit_actor_id=grantee_audit_actor_id,
            access_level=access_level,
            granted_by=claims.audit_actor_id,
            granted_at=now,
            expires_at=expires_at,
        )
        self._session.add(grant)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="NAMED_GRANT_CREATED",
            artifact_id=artifact.artifact_id,
            event_data={
                "grantee_audit_actor_id": str(grantee_audit_actor_id),
                "access_level": access_level,
                "expires_at": expires_at.isoformat(),
            },
            occurred_at=now,
        ))

        await self._session.commit()
        return grant

    async def revoke_grant(
        self, grant_id: uuid.UUID, artifact: Artifact, vault: Vault, claims: JWTClaims,
    ) -> NamedUserGrant:
        grant = await self._session.get(NamedUserGrant, grant_id)
        if grant is None or grant.artifact_id != artifact.artifact_id:
            raise _error(404, "GRANT_NOT_FOUND", "Named user grant not found on this artifact")
        if grant.revoked_at is not None:
            raise _error(409, "GRANT_ALREADY_REVOKED", "This grant has already been revoked")

        now = datetime.now(UTC)
        grant.revoked_at = now
        grant.revoked_by = claims.audit_actor_id

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="NAMED_GRANT_REVOKED",
            artifact_id=artifact.artifact_id,
            event_data={"grant_id": str(grant_id)},
            occurred_at=now,
        ))

        await self._session.commit()

        # Cache invalidated on NAMED_GRANT_REVOKED (spec §10.2).
        await invalidate_vault_access_cache(vault.vault_id, self._cache_redis)

        return grant
