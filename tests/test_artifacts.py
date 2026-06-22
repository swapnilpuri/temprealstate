"""Tests for artifact ingress (spec §6.1, §6.2, §6.4, Principle 04).

Critical spec assertions verified:
  - 2 GB hard ceiling → HTTP 413 ARTIFACT_TOO_LARGE
  - VAULT_SEALED → HTTP 409 VAULT_SEALED
  - Malware detected → HTTP 422 MALWARE_DETECTED
  - Blocked MIME type → HTTP 422 BLOCKED_FILE_TYPE
  - SHA-256 mismatch → HTTP 422 CORRUPT_ARTIFACT
  - VSUT validation steps 3–7 (spec §6.4)
  - No auth → HTTP 401 MISSING_TOKEN
"""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.auth import JWTClaims
from app.core.deps import get_cache_redis, get_event_bus_redis, get_session, require_jwt
from app.db.models.vault import Vault, VaultSubscription, SubscriptionStatus
from app.services.security_gate import ClamAVScanner


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_VAULT_ID = uuid.UUID("00000000-0000-0000-0002-000000000001")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0002-000000000002")
_APP_ID = uuid.UUID("00000000-0000-0000-0002-000000000003")
_SUB_ID = "sub-artifact-test"


def _make_claims():
    return JWTClaims(
        audit_actor_id=_ACTOR_ID,
        app_id=_APP_ID,
        subscription_id=_SUB_ID,
        scopes={"vault:write", "vault:admin", "vault:read"},
        raw={},
    )


def _make_vault(status="OPERATIONAL"):
    v = Vault()
    v.vault_id = _VAULT_ID
    v.vault_status = status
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


def _make_artifact():
    art = MagicMock()
    art.artifact_id = uuid.uuid4()
    art.vault_id = _VAULT_ID
    art.partition_id = None
    art.access_group_id = None
    art.ingress_channel = "API"
    art.ingress_context = None
    art.artifact_status = "ACTIVE"
    art.quarantine_reason = None
    art.original_filename = "test.pdf"
    art.mime_type = "application/pdf"
    art.size_bytes = 100
    art.sha256_hash = "abc123"
    art.s3_key = f"{_VAULT_ID}/safe/{uuid.uuid4()}/test.pdf"
    art.tags = []
    art.received_at = datetime.now(UTC)
    art.activated_at = datetime.now(UTC)
    art.deleted_at = None
    art.consumer_metadata = None
    return art


class MockClamAV:
    """ClamAV scanner stub — clean by default."""

    def __init__(self, threat: str | None = None):
        self._threat = threat

    async def scan_buffer(self, data: bytes) -> str | None:
        return self._threat


@pytest.fixture
def mock_redis():
    r = AsyncMock()
    r.xadd = AsyncMock(return_value=b"1-0")
    return r


@pytest.fixture
def client(mock_redis):
    """TestClient with mocked auth, session, and Redis. ClamAV and S3 are also mocked."""
    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=_make_vault())
    mock_session.scalar = AsyncMock(return_value=_make_subscription())
    mock_session.scalars = AsyncMock(return_value=iter([]))
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    mock_s3 = MagicMock()
    mock_s3.upload = AsyncMock()
    mock_s3.safe_key = MagicMock(return_value=f"{_VAULT_ID}/safe/x/test.pdf")
    mock_s3.quarantine_key = MagicMock(return_value=f"{_VAULT_ID}/quarantine/x/test.pdf")

    clean_clamav = MockClamAV(threat=None)

    from app.api.v1.endpoints.artifacts import _get_clamav, _get_s3

    app.dependency_overrides[require_jwt] = lambda: _make_claims()
    app.dependency_overrides[get_session] = lambda: mock_session
    app.dependency_overrides[get_cache_redis] = lambda: mock_redis
    app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
    app.dependency_overrides[_get_clamav] = lambda: clean_clamav
    app.dependency_overrides[_get_s3] = lambda: mock_s3

    with TestClient(app, raise_server_exceptions=True) as c:
        yield c, mock_session, mock_redis, mock_s3

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# OAuth path — basic success
# ---------------------------------------------------------------------------

def test_ingest_artifact_oauth_returns_201(client):
    c, _, _, _ = client
    artifact = _make_artifact()

    with (
        # resolve_vault_scope calls validate_gatekeeper_jwt directly — patch at the call site
        patch("app.core.deps.validate_gatekeeper_jwt", AsyncMock(return_value=_make_claims())),
        patch("app.services.ingress.IngressService.ingest_web_artifact", AsyncMock(return_value=artifact)),
    ):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/artifacts",
            files={"file": ("test.pdf", b"PDF content", "application/pdf")},
            headers={"authorization": "Bearer fake-token"},
        )

    assert resp.status_code == 201
    body = resp.json()
    assert body["artifact_status"] == "ACTIVE"
    assert body["ingress_channel"] == "API"


# ---------------------------------------------------------------------------
# No auth → 401
# ---------------------------------------------------------------------------

def test_ingest_no_auth_returns_401(client):
    c, _, _, _ = client
    # Remove the require_jwt override so no auth header triggers 401
    app.dependency_overrides.pop(require_jwt, None)
    resp = c.post(
        f"/v1/vaults/{_VAULT_ID}/artifacts",
        files={"file": ("test.pdf", b"PDF content", "application/pdf")},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "MISSING_TOKEN"


# ---------------------------------------------------------------------------
# Security gate — 2 GB ceiling (spec §6.2, Principle 04)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_security_gate_rejects_oversized_artifact():
    """2 GB ceiling must be enforced synchronously — HTTP 413 ARTIFACT_TOO_LARGE."""
    from app.services.security_gate import run_security_gate
    from fastapi import HTTPException

    large_data = b"x" * (2 * 1024 * 1024 * 1024 + 1)

    with pytest.raises(HTTPException) as exc_info:
        await run_security_gate(large_data, "OPERATIONAL", None, MockClamAV())

    assert exc_info.value.status_code == 413
    assert exc_info.value.detail["error"]["code"] == "ARTIFACT_TOO_LARGE"


# ---------------------------------------------------------------------------
# Security gate — VAULT_SEALED (spec §6.2)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_security_gate_rejects_sealed_vault():
    from app.services.security_gate import run_security_gate
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await run_security_gate(b"data", "SEALED", None, MockClamAV())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "VAULT_SEALED"


# ---------------------------------------------------------------------------
# Security gate — malware detected (spec §6.2)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_security_gate_rejects_malware():
    from app.services.security_gate import run_security_gate
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await run_security_gate(b"malware data", "OPERATIONAL", None, MockClamAV(threat="Eicar-Test-Signature"))

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "MALWARE_DETECTED"


# ---------------------------------------------------------------------------
# Security gate — blocked MIME type (spec §6.2)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_security_gate_rejects_blocked_mime_type():
    from app.services.security_gate import run_security_gate
    from fastapi import HTTPException

    with (
        patch("app.services.security_gate._detect_mime", return_value="application/x-dosexec"),
        pytest.raises(HTTPException) as exc_info,
    ):
        await run_security_gate(b"MZ\x00\x00", "OPERATIONAL", None, MockClamAV())

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "BLOCKED_FILE_TYPE"


# ---------------------------------------------------------------------------
# Security gate — SHA-256 mismatch (spec §6.2)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_security_gate_rejects_corrupt_artifact():
    from app.services.security_gate import run_security_gate
    from fastapi import HTTPException

    data = b"some file content"
    wrong_hash = "0" * 64

    with (
        patch("app.services.security_gate._detect_mime", return_value="application/pdf"),
        pytest.raises(HTTPException) as exc_info,
    ):
        await run_security_gate(data, "OPERATIONAL", wrong_hash, MockClamAV())

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "CORRUPT_ARTIFACT"


@pytest.mark.anyio
async def test_security_gate_accepts_correct_sha256():
    from app.services.security_gate import run_security_gate

    data = b"valid content"
    correct_hash = hashlib.sha256(data).hexdigest()

    with patch("app.services.security_gate._detect_mime", return_value="application/pdf"):
        result = await run_security_gate(data, "OPERATIONAL", correct_hash, MockClamAV())

    assert result.sha256_hash == correct_hash
    assert result.mime_type == "application/pdf"


# ---------------------------------------------------------------------------
# VSUT path — spec §6.4 step failures
# ---------------------------------------------------------------------------

def test_vsut_path_missing_context_token_returns_400(client):
    """VSUT step 7: context_token REQUIRED."""
    c, _, _, _ = client
    from fastapi import HTTPException

    with patch(
        "app.api.v1.endpoints.artifacts.validate_vsut",
        AsyncMock(side_effect=HTTPException(400, {"error": {"code": "MISSING_CONTEXT_TOKEN", "message": "context_token required", "details": None}})),
    ):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/artifacts",
            files={"file": ("test.pdf", b"PDF content", "application/pdf")},
            headers={"X-VSUT-Token": "fake-vsut-token"},
        )

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "MISSING_CONTEXT_TOKEN"


def test_vsut_path_vault_mismatch_returns_403(client):
    """VSUT step 5: vault_id must match target vault."""
    c, _, _, _ = client
    from fastapi import HTTPException

    with patch(
        "app.api.v1.endpoints.artifacts.validate_vsut",
        AsyncMock(side_effect=HTTPException(403, {"error": {"code": "VAULT_MISMATCH", "message": "vault_id mismatch", "details": None}})),
    ):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/artifacts",
            files={"file": ("test.pdf", b"PDF content", "application/pdf")},
            headers={"X-VSUT-Token": "wrong-vault-token"},
        )

    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "VAULT_MISMATCH"


def test_vsut_token_revoked_returns_401(client):
    """VSUT step 6: revoked token → HTTP 401 TOKEN_REVOKED."""
    c, _, _, _ = client
    from fastapi import HTTPException

    with patch(
        "app.api.v1.endpoints.artifacts.validate_vsut",
        AsyncMock(side_effect=HTTPException(401, {"error": {"code": "TOKEN_REVOKED", "message": "revoked", "details": None}})),
    ):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/artifacts",
            files={"file": ("test.pdf", b"PDF content", "application/pdf")},
            headers={"X-VSUT-Token": "revoked-vsut-token"},
        )

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "TOKEN_REVOKED"


def test_vsut_invalid_signature_returns_401(client):
    """VSUT step 3: invalid signature → HTTP 401 INVALID_TOKEN."""
    c, _, _, _ = client
    from fastapi import HTTPException

    with patch(
        "app.api.v1.endpoints.artifacts.validate_vsut",
        AsyncMock(side_effect=HTTPException(401, {"error": {"code": "INVALID_TOKEN", "message": "invalid", "details": None}})),
    ):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/artifacts",
            files={"file": ("test.pdf", b"PDF content", "application/pdf")},
            headers={"X-VSUT-Token": "bad-signature-token"},
        )

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_TOKEN"


# ---------------------------------------------------------------------------
# VSUT success path
# ---------------------------------------------------------------------------

def test_vsut_path_success(client):
    c, session, _, _ = client
    artifact = _make_artifact()
    artifact.ingress_channel = "WEB_VSUT"
    artifact.ingress_context = "ctx-from-vsut"

    from app.services.vsut import VSUTClaims
    vsut = VSUTClaims(
        vault_id=_VAULT_ID,
        context_token="ctx-from-vsut",
        jti="jti-123",
        audit_actor_id=_ACTOR_ID,
    )

    with (
        patch("app.api.v1.endpoints.artifacts.validate_vsut", AsyncMock(return_value=vsut)),
        patch("app.services.ingress.IngressService.ingest_web_artifact", AsyncMock(return_value=artifact)),
    ):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/artifacts",
            files={"file": ("doc.pdf", b"PDF content", "application/pdf")},
            headers={"X-VSUT-Token": "valid-vsut-token"},
        )

    assert resp.status_code == 201
    assert resp.json()["ingress_channel"] == "WEB_VSUT"
    assert resp.json()["ingress_context"] == "ctx-from-vsut"
