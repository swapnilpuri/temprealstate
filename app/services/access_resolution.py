"""Effective group resolution algorithm (spec §10.2).

Priority order:
  1. Named User Grant — non-expired, non-revoked grant for (user, artifact). Wins outright.
  2. Access Group membership — (artifact.access_group_id, claims.role_label) -> access_level.
  3/4. FULL / CONFIGURABLE — caller proceeds.
  5/6. NONE, or no membership row for this role_label, or artifact has no access_group_id
       (the "Unclassified" catch-all has no membership matrix) — caller returns HTTP 404.

The group-membership half of the lookup is materialised in Redis per (vault_id, group_id,
role_label), since it changes rarely and is the expensive (DB) half. Named grants are looked up
live every time — there are few of them per artifact and they're already indexed.

Cache invalidation: spec §10.2 says the cache is invalidated on ACCESS_GROUP_MODIFIED and
NAMED_GRANT_REVOKED. Implemented as a per-vault version counter rather than deleting individual
keys, so invalidation is O(1) regardless of how many (group, role_label) pairs are cached.
"""

import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.access_group import AccessGroupMembership
from app.db.models.artifact import Artifact
from app.db.models.named_grant import NamedUserGrant

_CACHE_TTL_SECONDS = 300


def _version_key(vault_id: uuid.UUID) -> str:
    return f"vc:access:version:{vault_id}"


async def _current_version(vault_id: uuid.UUID, redis: Redis) -> str:
    version = await redis.get(_version_key(vault_id))
    return version or "0"


async def invalidate_vault_access_cache(vault_id: uuid.UUID, redis: Redis) -> None:
    """Bump the per-vault cache version — every previously cached entry becomes unreachable."""
    await redis.incr(_version_key(vault_id))


async def resolve_access_level(
    session: AsyncSession,
    redis: Redis,
    artifact: Artifact,
    audit_actor_id: uuid.UUID,
    role_label: str | None,
) -> str:
    """Returns FULL, CONFIGURABLE, or NONE (spec §10.2). NONE means the caller must return 404."""
    now = datetime.now(UTC)

    # Priority 1 — Named User Grant (skips all remaining steps if present).
    grant = await session.scalar(
        select(NamedUserGrant).where(
            NamedUserGrant.artifact_id == artifact.artifact_id,
            NamedUserGrant.grantee_audit_actor_id == audit_actor_id,
            NamedUserGrant.revoked_at.is_(None),
            NamedUserGrant.expires_at > now,
        )
    )
    if grant is not None:
        return grant.access_level

    # Priority 2 — Access Group membership. No group assigned = Unclassified catch-all, which
    # has no membership matrix to consult — treated as NONE (spec §10.2 step 6).
    if artifact.access_group_id is None or role_label is None:
        return "NONE"

    cached = await _get_cached_membership(redis, artifact.vault_id, artifact.access_group_id, role_label)
    if cached is not None:
        return cached

    membership = await session.scalar(
        select(AccessGroupMembership).where(
            AccessGroupMembership.group_id == artifact.access_group_id,
            AccessGroupMembership.role_label == role_label,
        )
    )
    access_level = membership.access_level if membership is not None else "NONE"

    await _set_cached_membership(redis, artifact.vault_id, artifact.access_group_id, role_label, access_level)
    return access_level


async def _get_cached_membership(
    redis: Redis, vault_id: uuid.UUID, group_id: uuid.UUID, role_label: str,
) -> str | None:
    version = await _current_version(vault_id, redis)
    return await redis.get(f"vc:access:v{version}:{vault_id}:{group_id}:{role_label}")


async def _set_cached_membership(
    redis: Redis, vault_id: uuid.UUID, group_id: uuid.UUID, role_label: str, access_level: str,
) -> None:
    version = await _current_version(vault_id, redis)
    await redis.setex(f"vc:access:v{version}:{vault_id}:{group_id}:{role_label}", _CACHE_TTL_SECONDS, access_level)
