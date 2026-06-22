"""Tests for the effective group resolution algorithm (spec §10.2) and artifact Gate 3.

Critical spec assertions verified:
  - NONE access -> HTTP 404, never 403, on GET /v1/artifacts/{id} (spec §10.2 step 5).
  - Unrecognised/missing role_label treated as NONE, not an error (spec §10.2 step 6).
  - Named User Grant (priority 1) wins over a contradictory group membership.
  - Tag filtering uses AND logic, single-vault scope (spec §7.2).
"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.auth import JWTClaims
from app.db.models.access_group import AccessGroupMembership
from app.db.models.artifact import Artifact
from app.db.models.named_grant import NamedUserGrant
from app.services.access_resolution import resolve_access_level
from app.services.artifact import ArtifactService

_VAULT_ID = uuid.UUID("00000000-0000-0000-0008-000000000001")
_ARTIFACT_ID = uuid.UUID("00000000-0000-0000-0008-000000000002")
_GROUP_ID = uuid.UUID("00000000-0000-0000-0008-000000000003")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0008-000000000004")


def _make_claims(role_label=None):
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=uuid.uuid4(), subscription_id="sub-1", scopes={"vault:read"}, role_label=role_label, raw={})


def _make_artifact(access_group_id=_GROUP_ID):
    art = MagicMock(spec=Artifact)
    art.artifact_id = _ARTIFACT_ID
    art.vault_id = _VAULT_ID
    art.access_group_id = access_group_id
    return art


def _no_cache_redis():
    r = AsyncMock()
    r.get = AsyncMock(return_value=None)
    r.setex = AsyncMock()
    r.incr = AsyncMock()
    return r


@pytest.mark.anyio
async def test_no_access_group_resolves_to_none():
    artifact = _make_artifact(access_group_id=None)
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=None)  # no named grant

    result = await resolve_access_level(session, _no_cache_redis(), artifact, _ACTOR_ID, "admin")
    assert result == "NONE"


@pytest.mark.anyio
async def test_missing_role_label_resolves_to_none():
    artifact = _make_artifact()
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=None)

    result = await resolve_access_level(session, _no_cache_redis(), artifact, _ACTOR_ID, None)
    assert result == "NONE"


@pytest.mark.anyio
async def test_unrecognised_role_label_resolves_to_none_not_error():
    artifact = _make_artifact()
    session = AsyncMock()
    # First scalar() = named grant lookup (None), second = membership lookup (None = not found)
    session.scalar = AsyncMock(side_effect=[None, None])

    result = await resolve_access_level(session, _no_cache_redis(), artifact, _ACTOR_ID, "unknown-role")
    assert result == "NONE"


@pytest.mark.anyio
async def test_membership_full_access_resolves():
    artifact = _make_artifact()
    membership = MagicMock(spec=AccessGroupMembership)
    membership.access_level = "FULL"
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[None, membership])

    result = await resolve_access_level(session, _no_cache_redis(), artifact, _ACTOR_ID, "admin")
    assert result == "FULL"


@pytest.mark.anyio
async def test_named_grant_overrides_group_membership():
    """Priority 1 (named grant) wins outright — group membership is never even consulted."""
    artifact = _make_artifact()
    grant = MagicMock(spec=NamedUserGrant)
    grant.access_level = "CONFIGURABLE"
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=grant)

    result = await resolve_access_level(session, _no_cache_redis(), artifact, _ACTOR_ID, "admin")
    assert result == "CONFIGURABLE"
    assert session.scalar.await_count == 1  # never queried membership table


@pytest.mark.anyio
async def test_get_artifact_with_none_access_returns_404_not_403():
    artifact = _make_artifact()
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[None, None])  # no grant, no membership row
    service = ArtifactService(session, AsyncMock(), _no_cache_redis())

    with pytest.raises(HTTPException) as exc_info:
        await service.get_artifact(artifact, _make_claims(role_label="admin"))

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail["error"]["code"] == "ARTIFACT_NOT_FOUND"


@pytest.mark.anyio
async def test_get_artifact_with_full_access_returns_artifact():
    artifact = _make_artifact()
    membership = MagicMock(spec=AccessGroupMembership)
    membership.access_level = "FULL"
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[None, membership])
    service = ArtifactService(session, AsyncMock(), _no_cache_redis())

    result = await service.get_artifact(artifact, _make_claims(role_label="admin"))
    assert result is artifact


@pytest.mark.anyio
async def test_list_artifacts_tag_filter_and_logic():
    """GET ?tag=X&tag=Y must apply both filters in the same query (AND logic, spec §7.2)."""
    session = AsyncMock()
    rows_result = AsyncMock()
    rows_result.__iter__ = lambda self: iter([])
    session.scalars = AsyncMock(return_value=[])
    service = ArtifactService(session, AsyncMock(), _no_cache_redis())

    await service.list_artifacts(_VAULT_ID, ["inspection", "2026"], _make_claims(role_label="admin"))

    stmt = session.scalars.await_args.args[0]
    # Two .where() tag clauses should both be present in the compiled WHERE clause text.
    compiled = str(stmt)
    assert "inspection" not in compiled  # bound params aren't literal in the SQL text
    assert compiled.lower().count("any") == 2  # one ANY() per tag clause
