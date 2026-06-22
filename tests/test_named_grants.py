"""Tests for named user grants (spec §17).

Critical spec assertions verified:
  - Maximum 90 days from granted_at — enforced, not just documented (spec §17).
  - Revoking a grant invalidates the vault's access-resolution cache (spec §10.2).
"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact
from app.db.models.named_grant import NamedUserGrant
from app.db.models.vault import Vault
from app.services.named_grant import NamedUserGrantService

_VAULT_ID = uuid.UUID("00000000-0000-0000-0007-000000000001")
_ARTIFACT_ID = uuid.UUID("00000000-0000-0000-0007-000000000002")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0007-000000000003")
_GRANTEE_ID = uuid.UUID("00000000-0000-0000-0007-000000000004")


def _make_claims():
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=uuid.uuid4(), subscription_id="sub-1", scopes={"vault:admin"}, raw={})


def _make_vault(status="OPERATIONAL"):
    v = Vault()
    v.vault_id = _VAULT_ID
    v.vault_status = status
    v.storage_bytes = 0
    return v


def _make_artifact():
    art = MagicMock(spec=Artifact)
    art.artifact_id = _ARTIFACT_ID
    art.vault_id = _VAULT_ID
    return art


@pytest.mark.anyio
async def test_grant_exceeding_90_days_rejected():
    session = AsyncMock()
    redis = AsyncMock()
    service = NamedUserGrantService(session, redis)

    too_far = datetime.now(UTC) + timedelta(days=91)

    with pytest.raises(HTTPException) as exc_info:
        await service.create_grant(_make_artifact(), _make_vault(), _GRANTEE_ID, "FULL", too_far, _make_claims())

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "GRANT_DURATION_EXCEEDED"


@pytest.mark.anyio
async def test_grant_within_90_days_accepted():
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()
    redis = AsyncMock()
    service = NamedUserGrantService(session, redis)

    within = datetime.now(UTC) + timedelta(days=89)
    grant = await service.create_grant(_make_artifact(), _make_vault(), _GRANTEE_ID, "FULL", within, _make_claims())

    assert grant.expires_at == within


@pytest.mark.anyio
async def test_grant_in_the_past_rejected():
    session = AsyncMock()
    redis = AsyncMock()
    service = NamedUserGrantService(session, redis)

    past = datetime.now(UTC) - timedelta(days=1)

    with pytest.raises(HTTPException) as exc_info:
        await service.create_grant(_make_artifact(), _make_vault(), _GRANTEE_ID, "FULL", past, _make_claims())

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_EXPIRY"


@pytest.mark.anyio
async def test_revoke_grant_invalidates_access_cache():
    grant = MagicMock(spec=NamedUserGrant)
    grant.grant_id = uuid.uuid4()
    grant.artifact_id = _ARTIFACT_ID
    grant.revoked_at = None

    session = AsyncMock()
    session.get = AsyncMock(return_value=grant)
    session.add = MagicMock()
    session.commit = AsyncMock()
    redis = AsyncMock()
    redis.incr = AsyncMock()

    service = NamedUserGrantService(session, redis)
    await service.revoke_grant(grant.grant_id, _make_artifact(), _make_vault(), _make_claims())

    assert grant.revoked_at is not None
    redis.incr.assert_awaited_once()
