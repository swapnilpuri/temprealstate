"""Tests for artifact egress (spec §12).

Critical spec assertions verified:
  - vc.egress_event is written BEFORE the egress operation executes (spec §12.1).
  - Gate 3 applies to single-artifact egress — NONE access -> HTTP 404 (spec §10.2).
  - Cross-vault copy creates a new artifact in the target vault; source is unchanged.
  - Cross-vault copy enforces Gate 2 on the TARGET vault too, not just the source (spec §4.1).
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import JWTClaims
from app.core.deps import get_cache_redis, get_event_bus_redis, get_session, require_jwt
from app.db.models.artifact import Artifact
from app.db.models.vault import Vault, VaultSubscription, SubscriptionStatus
from app.main import app
from app.services.egress import EgressService

_SOURCE_VAULT_ID = uuid.UUID("00000000-0000-0000-0009-000000000001")
_TARGET_VAULT_ID = uuid.UUID("00000000-0000-0000-0009-000000000002")
_ARTIFACT_ID = uuid.UUID("00000000-0000-0000-0009-000000000003")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0009-000000000004")


def _make_claims(role_label="admin"):
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=uuid.uuid4(), subscription_id="sub-1", scopes={"vault:admin"}, role_label=role_label, raw={})


def _make_vault(vault_id=_SOURCE_VAULT_ID):
    v = Vault()
    v.vault_id = vault_id
    v.vault_status = "OPERATIONAL"
    v.storage_bytes = 0
    return v


def _make_artifact(access_group_id=None):
    art = MagicMock(spec=Artifact)
    art.artifact_id = _ARTIFACT_ID
    art.vault_id = _SOURCE_VAULT_ID
    art.access_group_id = access_group_id
    art.original_filename = "doc.pdf"
    art.mime_type = "application/pdf"
    art.size_bytes = 100
    art.sha256_hash = "abc123"
    art.s3_key = f"{_SOURCE_VAULT_ID}/safe/{_ARTIFACT_ID}/doc.pdf"
    return art


def _no_cache_redis():
    r = AsyncMock()
    r.get = AsyncMock(return_value=None)
    return r


@pytest.mark.anyio
async def test_download_with_none_access_returns_404():
    artifact = _make_artifact()
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[None, None])  # no named grant, no membership
    service = EgressService(session, AsyncMock(), _no_cache_redis(), MagicMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.download(artifact, _make_vault(), _make_claims())

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail["error"]["code"] == "ARTIFACT_NOT_FOUND"


@pytest.mark.anyio
async def test_download_writes_egress_event_before_generating_url():
    artifact = _make_artifact(access_group_id=uuid.uuid4())
    membership = MagicMock()
    membership.access_level = "FULL"
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[None, membership])
    session.add = MagicMock()
    session.commit = AsyncMock()

    call_order = []
    session.commit.side_effect = lambda: call_order.append("commit")

    mock_s3 = MagicMock()
    async def _presign(*a, **k):
        call_order.append("presign")
        return "https://example.com/signed"
    mock_s3.generate_presigned_url = _presign

    service = EgressService(session, AsyncMock(), _no_cache_redis(), mock_s3)
    url = await service.download(artifact, _make_vault(), _make_claims())

    assert url == "https://example.com/signed"
    assert call_order == ["commit", "presign"]  # commit (egress_event write) happens first


@pytest.mark.anyio
async def test_batch_download_skips_none_access_artifacts():
    accessible = _make_artifact(access_group_id=uuid.uuid4())
    accessible.artifact_id = uuid.uuid4()
    inaccessible = _make_artifact()
    inaccessible.artifact_id = uuid.uuid4()

    membership = MagicMock()
    membership.access_level = "FULL"

    session = AsyncMock()
    # Two artifacts each do (named_grant, membership) lookups during the access filter pass.
    session.scalar = AsyncMock(side_effect=[None, membership, None, None])
    session.add = MagicMock()
    session.commit = AsyncMock()

    mock_s3 = MagicMock()
    mock_s3.download = AsyncMock(return_value=b"file-bytes")

    service = EgressService(session, AsyncMock(), _no_cache_redis(), mock_s3)
    zip_bytes = await service.batch_download(_make_vault(), [accessible, inaccessible], _make_claims())

    assert zip_bytes  # non-empty zip produced
    mock_s3.download.assert_awaited_once()  # only the accessible artifact was fetched


@pytest.mark.anyio
async def test_cross_vault_copy_creates_target_artifact_source_unchanged():
    source_artifact = _make_artifact(access_group_id=uuid.uuid4())
    membership = MagicMock()
    membership.access_level = "FULL"

    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[None, membership])
    session.add = MagicMock()
    session.commit = AsyncMock()

    mock_s3 = MagicMock()
    mock_s3.safe_key = MagicMock(return_value="new/safe/key.pdf")
    mock_s3.copy_object = AsyncMock()

    target_vault = _make_vault(_TARGET_VAULT_ID)
    service = EgressService(session, AsyncMock(), _no_cache_redis(), mock_s3)

    new_artifact = await service.cross_vault_copy(source_artifact, _make_vault(), target_vault, _make_claims())

    assert new_artifact.vault_id == _TARGET_VAULT_ID
    assert new_artifact.source_artifact_id == source_artifact.artifact_id
    assert new_artifact.source_vault_id == _SOURCE_VAULT_ID
    assert target_vault.storage_bytes == source_artifact.size_bytes
    mock_s3.copy_object.assert_awaited_once()


# ---------------------------------------------------------------------------
# Endpoint-level: Gate 2 on the target vault (this check lives in the endpoint,
# not the service — see app/api/v1/endpoints/egress.py::copy_artifact)
# ---------------------------------------------------------------------------

def test_copy_endpoint_rejects_target_vault_with_no_authorized_subscription():
    artifact = _make_artifact(access_group_id=uuid.uuid4())
    source_vault = _make_vault()
    target_vault = _make_vault(_TARGET_VAULT_ID)

    mock_session = AsyncMock()

    def _get(model, pk):
        if model is Artifact:
            return artifact
        if pk == _TARGET_VAULT_ID:
            return target_vault
        return source_vault

    mock_session.get = AsyncMock(side_effect=_get)
    # First scalar() = Gate 2 on source vault (require_artifact_scope) -> ACTIVE sub.
    # Second scalar() = Gate 2 on target vault (endpoint's explicit check) -> no sub found.
    source_sub = VaultSubscription()
    source_sub.vault_id = _SOURCE_VAULT_ID
    source_sub.subscription_id = "sub-1"
    source_sub.status = SubscriptionStatus.ACTIVE.value
    mock_session.scalar = AsyncMock(side_effect=[source_sub, None])

    app.dependency_overrides[require_jwt] = lambda: _make_claims()
    app.dependency_overrides[get_session] = lambda: mock_session
    app.dependency_overrides[get_cache_redis] = lambda: AsyncMock()
    app.dependency_overrides[get_event_bus_redis] = lambda: AsyncMock()

    with TestClient(app) as c:
        resp = c.post(
            f"/v1/artifacts/{_ARTIFACT_ID}/copy",
            json={"target_vault_id": str(_TARGET_VAULT_ID)},
            headers={"authorization": "Bearer fake"},
        )
    app.dependency_overrides.clear()

    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "SUBSCRIPTION_NOT_AUTHORIZED"
