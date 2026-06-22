"""Tests for quarantine disposition actions (spec §8.1, §8.2, §18.2).

Critical spec assertions verified:
  - vault:superadmin required for ASSIGN CONTEXT, not vault:admin
  - APPROVE blocked until ASSIGN CONTEXT completed for UNRESOLVED_CONTEXT artifacts
  - assigned_context is a one-time write
  - TRUST SENDER only applies to EMAIL_BASE/EMAIL_ALIAS channels
  - RE-QUARANTINE only valid from ACTIVE status
  - REJECT permanently deletes the S3 object and moves artifact to TOMBSTONE
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.core.auth import JWTClaims
from app.core.deps import get_event_bus_redis, get_session, require_jwt
from app.db.models.artifact import Artifact
from app.db.models.quarantine import QuarantineEvent
from app.db.models.vault import Vault, VaultSubscription, SubscriptionStatus
from app.services.quarantine import QuarantineService

_VAULT_ID = uuid.UUID("00000000-0000-0000-0003-000000000001")
_ARTIFACT_ID = uuid.UUID("00000000-0000-0000-0003-000000000002")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0003-000000000003")
_APP_ID = uuid.UUID("00000000-0000-0000-0003-000000000004")
_SUB_ID = "sub-quarantine-test"


def _make_claims(scopes=frozenset({"vault:admin", "vault:read"})):
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=_APP_ID, subscription_id=_SUB_ID, scopes=set(scopes), raw={})


def _make_vault(status="OPERATIONAL"):
    v = Vault()
    v.vault_id = _VAULT_ID
    v.vault_status = status
    v.storage_bytes = 0
    return v


def _make_subscription():
    s = VaultSubscription()
    s.id = uuid.uuid4()
    s.vault_id = _VAULT_ID
    s.subscription_id = _SUB_ID
    s.authorized_by = _ACTOR_ID
    s.authorized_at = datetime.now(UTC)
    s.status = SubscriptionStatus.ACTIVE.value
    s.status_changed_at = None
    return s


def _make_artifact(**overrides):
    art = MagicMock(spec=Artifact)
    art.artifact_id = _ARTIFACT_ID
    art.vault_id = _VAULT_ID
    art.ingress_channel = "EMAIL_BASE"
    art.ingress_context = None
    art.assigned_context = None
    art.artifact_status = "QUARANTINED"
    art.quarantine_reason = "UNTRUSTED_SENDER"
    art.original_filename = "invoice.pdf"
    art.mime_type = "application/pdf"
    art.size_bytes = 100
    art.s3_key = f"{_VAULT_ID}/quarantine/{_ARTIFACT_ID}/invoice.pdf"
    art.sender_address = "sender@example.com"
    art.received_at = datetime.now(UTC)
    art.consumer_metadata = None
    art.effective_ingress_context = None
    for k, v in overrides.items():
        setattr(art, k, v)
    return art


@pytest.fixture
def mock_redis():
    r = AsyncMock()
    r.xadd = AsyncMock(return_value=b"1-0")
    return r


def _make_client(mock_redis, scopes=frozenset({"vault:admin", "vault:read"})):
    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    app.dependency_overrides[require_jwt] = lambda: _make_claims(scopes)
    app.dependency_overrides[get_session] = lambda: mock_session
    app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis

    return mock_session


# ---------------------------------------------------------------------------
# Scope enforcement — ASSIGN CONTEXT requires vault:superadmin, not vault:admin
# ---------------------------------------------------------------------------

def test_assign_context_with_only_vault_admin_returns_403(mock_redis):
    mock_session = _make_client(mock_redis, scopes={"vault:admin"})

    with TestClient(app) as c:
        resp = c.post(
            f"/v1/quarantine/{_ARTIFACT_ID}/assign-context",
            json={"assigned_context": "manual-context"},
            headers={"authorization": "Bearer fake"},
        )
    app.dependency_overrides.clear()

    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "INSUFFICIENT_SCOPE"


def test_assign_context_with_superadmin_succeeds(mock_redis):
    mock_session = _make_client(mock_redis, scopes={"vault:superadmin"})
    artifact = _make_artifact(ingress_context="UNRESOLVED")
    vault = _make_vault()
    mock_session.get = AsyncMock(side_effect=lambda model, *_: artifact if model is Artifact else vault)
    mock_session.scalar = AsyncMock(return_value=_make_subscription())

    with TestClient(app) as c:
        resp = c.post(
            f"/v1/quarantine/{_ARTIFACT_ID}/assign-context",
            json={"assigned_context": "manual-context"},
            headers={"authorization": "Bearer fake"},
        )
    app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert artifact.assigned_context == "manual-context"


# ---------------------------------------------------------------------------
# Service-level: APPROVE blocked until ASSIGN CONTEXT done (spec §8.1)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_approve_unresolved_context_without_assignment_returns_409():
    artifact = _make_artifact(quarantine_reason="UNRESOLVED_CONTEXT", ingress_context="UNRESOLVED", assigned_context=None)
    session = AsyncMock()
    service = QuarantineService(session, AsyncMock(), MagicMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.approve(artifact, _make_vault(), _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "ASSIGN_CONTEXT_REQUIRED"


@pytest.mark.anyio
async def test_approve_moves_artifact_to_active_and_safe_zone():
    artifact = _make_artifact()
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()

    mock_s3 = MagicMock()
    mock_s3.safe_key = MagicMock(return_value=f"{_VAULT_ID}/safe/{_ARTIFACT_ID}/invoice.pdf")
    mock_s3.move_object = AsyncMock()

    service = QuarantineService(session, AsyncMock(), mock_s3)
    result = await service.approve(artifact, _make_vault(), _make_claims())

    assert result.artifact_status == "ACTIVE"
    mock_s3.move_object.assert_awaited_once()
    # APPROVE inserts a new append-only QuarantineEvent row — never mutates an existing one.
    inserted = [call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], QuarantineEvent)]
    assert len(inserted) == 1
    assert inserted[0].decision == "APPROVED"
    assert inserted[0].decided_by == _ACTOR_ID


# ---------------------------------------------------------------------------
# Service-level: REJECT deletes S3 object, moves to TOMBSTONE
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_reject_deletes_s3_object_and_tombstones():
    artifact = _make_artifact()
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()

    mock_s3 = MagicMock()
    mock_s3.delete = AsyncMock()

    service = QuarantineService(session, AsyncMock(), mock_s3)
    result = await service.reject(artifact, _make_vault(), _make_claims())

    assert result.artifact_status == "TOMBSTONE"
    mock_s3.delete.assert_awaited_once_with(artifact.s3_key)
    inserted = [call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], QuarantineEvent)]
    assert len(inserted) == 1
    assert inserted[0].decision == "REJECTED"


# ---------------------------------------------------------------------------
# Service-level: TRUST SENDER only for EMAIL_BASE/EMAIL_ALIAS
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_trust_sender_rejected_for_non_email_channel():
    artifact = _make_artifact(ingress_channel="WEB_OAUTH")
    session = AsyncMock()
    service = QuarantineService(session, AsyncMock(), MagicMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.trust_sender(artifact, _make_vault(), _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "TRUST_SENDER_NOT_APPLICABLE"


# ---------------------------------------------------------------------------
# Service-level: ASSIGN CONTEXT is one-time write
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_assign_context_twice_returns_409():
    artifact = _make_artifact(ingress_context="UNRESOLVED", assigned_context="already-set")
    session = AsyncMock()
    service = QuarantineService(session, AsyncMock(), MagicMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.assign_context(artifact, _make_vault(), "new-value", _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "CONTEXT_ALREADY_ASSIGNED"


@pytest.mark.anyio
async def test_assign_context_non_unresolved_returns_409():
    artifact = _make_artifact(ingress_context="some-ctx", assigned_context=None)
    session = AsyncMock()
    service = QuarantineService(session, AsyncMock(), MagicMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.assign_context(artifact, _make_vault(), "new-value", _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "ASSIGN_CONTEXT_NOT_APPLICABLE"


# ---------------------------------------------------------------------------
# Service-level: RE-QUARANTINE only valid from ACTIVE
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_re_quarantine_requires_active_status():
    artifact = _make_artifact(artifact_status="QUARANTINED")
    session = AsyncMock()
    service = QuarantineService(session, AsyncMock(), MagicMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.re_quarantine(artifact, _make_vault(), _make_claims())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "ARTIFACT_NOT_ACTIVE"


@pytest.mark.anyio
async def test_re_quarantine_from_active_moves_to_quarantine_zone():
    artifact = _make_artifact(artifact_status="ACTIVE", quarantine_reason=None)
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()

    mock_s3 = MagicMock()
    mock_s3.quarantine_key = MagicMock(return_value=f"{_VAULT_ID}/quarantine/{_ARTIFACT_ID}/invoice.pdf")
    mock_s3.move_object = AsyncMock()

    service = QuarantineService(session, AsyncMock(), mock_s3)
    result = await service.re_quarantine(artifact, _make_vault(), _make_claims())

    assert result.artifact_status == "QUARANTINED"
    assert result.quarantine_reason == "CONSUMER_REQUARANTINED"
    mock_s3.move_object.assert_awaited_once()
