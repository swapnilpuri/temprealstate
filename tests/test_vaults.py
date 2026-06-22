"""Vault API tests — Phase A spec invariants (spec §3, §4).

Tests run against a mocked service layer so no real DB or Redis is required.
The tests cover the non-negotiable spec invariants that the endpoint layer enforces:
  - Slug immutability: PATCH email_slug/url_slug → HTTP 400
  - VAULT_EXISTS: POST with known anchor returns HTTP 200 (not 409)
  - VAULT_SEALED: writes on a SEALED vault → HTTP 409
  - Gate 2: no subscription → HTTP 403
  - No unseal endpoint
"""

import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.auth import JWTClaims
from app.core.deps import require_jwt, get_event_bus_redis, get_cache_redis, require_vault_scope
from app.db.models.vault import Vault, VaultSubscription, VaultStatus, SubscriptionStatus
from app.db.session import get_session
from app.main import app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

OWNER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
APP_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")
VAULT_ID = uuid.UUID("00000000-0000-0000-0000-000000000010")
ANCHOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000020")
SUB_ID = "test-subscription-abc"


def _make_claims(scopes: set[str] | None = None) -> JWTClaims:
    return JWTClaims(
        audit_actor_id=OWNER_ID,
        app_id=APP_ID,
        subscription_id=SUB_ID,
        scopes=scopes or {"vault:create", "vault:read", "vault:write", "vault:admin", "vault:subscription-admin"},
        raw={},
    )


def _make_vault(status: str = "OPERATIONAL") -> Vault:
    v = Vault()
    v.vault_id = VAULT_ID
    v.owner_user_id = OWNER_ID
    v.anchor_id = ANCHOR_ID
    v.email_slug = "test-slug"
    v.url_slug = "test-slug"
    v.vault_status = status
    v.storage_bytes = 0
    v.created_at = datetime.now(UTC)
    v.sealed_at = None
    v.consumer_metadata = None
    return v


def _make_subscription() -> VaultSubscription:
    s = VaultSubscription()
    s.id = uuid.uuid4()
    s.vault_id = VAULT_ID
    s.subscription_id = SUB_ID
    s.authorized_by = OWNER_ID
    s.authorized_at = datetime.now(UTC)
    s.status = SubscriptionStatus.ACTIVE.value
    s.status_changed_at = None
    return s


@pytest.fixture
def mock_redis():
    r = AsyncMock()
    r.xadd = AsyncMock(return_value=b"1-0")
    return r


@pytest.fixture
def client(mock_redis):
    """TestClient with all external dependencies overridden.

    scalar returns a valid subscription so that Gate 2 passes for vault-scoped requests.
    Tests that specifically need Gate 2 to fail create their own mock session.
    """
    app.dependency_overrides[require_jwt] = lambda: _make_claims()
    app.dependency_overrides[get_cache_redis] = lambda: mock_redis
    app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis

    mock_session = AsyncMock()
    mock_session.scalar = AsyncMock(return_value=_make_subscription())  # Gate 2 passes
    mock_session.scalars = AsyncMock(return_value=iter([]))
    mock_session.get = AsyncMock(return_value=_make_vault())
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    app.dependency_overrides[get_session] = lambda: mock_session

    with TestClient(app, raise_server_exceptions=True) as c:
        yield c

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Slug immutability (spec §3.2 — principle 02)
# ---------------------------------------------------------------------------

class TestSlugImmutability:
    def test_patch_email_slug_returns_400(self, client):
        """PATCH with email_slug must return 400 IMMUTABLE_FIELD (spec §3.2)."""
        resp = client.patch(
            f"/v1/vaults/{VAULT_ID}",
            json={"email_slug": "new-slug"},
            headers={"authorization": "Bearer fake"},
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "IMMUTABLE_FIELD"

    def test_patch_url_slug_returns_400(self, client):
        """PATCH with url_slug must return 400 IMMUTABLE_FIELD (spec §3.2)."""
        resp = client.patch(
            f"/v1/vaults/{VAULT_ID}",
            json={"url_slug": "new-slug"},
            headers={"authorization": "Bearer fake"},
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "IMMUTABLE_FIELD"

    def test_patch_consumer_metadata_succeeds(self, client):
        """PATCH consumer_metadata (the only mutable field) must not raise."""
        resp = client.patch(
            f"/v1/vaults/{VAULT_ID}",
            json={"consumer_metadata": {"key": "value"}},
            headers={"authorization": "Bearer fake"},
        )
        # The mock session returns an OPERATIONAL vault; patch should succeed
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# VAULT_EXISTS short-circuit (spec §3.3 step 4)
# ---------------------------------------------------------------------------

class TestVaultExists:
    def test_create_returns_200_with_vault_exists_result(self, mock_redis):
        """When UNIQUE(owner_user_id, anchor_id) exists, POST /vaults returns 200 VAULT_EXISTS."""
        existing_vault = _make_vault()
        existing_sub = _make_subscription()

        # Mock session: scalar returns existing vault (UNIQUE check hit)
        mock_session = AsyncMock()
        mock_session.scalar = AsyncMock(return_value=existing_vault)
        mock_session.scalars = AsyncMock(return_value=iter([existing_sub]))
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.begin = MagicMock(return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock()))

        app.dependency_overrides[require_jwt] = lambda: _make_claims()
        app.dependency_overrides[get_cache_redis] = lambda: mock_redis
        app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
        app.dependency_overrides[get_session] = lambda: mock_session

        with TestClient(app) as c:
            resp = c.post(
                "/v1/vaults",
                json={"anchor_id": str(ANCHOR_ID)},
                headers={"authorization": "Bearer fake"},
            )

        app.dependency_overrides.clear()

        assert resp.status_code == 200
        body = resp.json()
        assert body["result"] == "VAULT_EXISTS"
        assert body["vault_id"] == str(VAULT_ID)
        assert "subscriptions" in body


# ---------------------------------------------------------------------------
# SEALED vault write protection (spec §3.4)
# ---------------------------------------------------------------------------

class TestSealedVault:
    def test_patch_sealed_vault_returns_409(self, mock_redis):
        """PATCH on a SEALED vault must return HTTP 409 VAULT_SEALED (spec §3.4)."""
        sealed_vault = _make_vault(status="SEALED")
        sealed_sub = _make_subscription()

        mock_session = AsyncMock()
        mock_session.get = AsyncMock(return_value=sealed_vault)
        mock_session.scalar = AsyncMock(return_value=sealed_sub)
        mock_session.scalars = AsyncMock(return_value=iter([]))
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.begin = MagicMock(return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock()))

        app.dependency_overrides[require_jwt] = lambda: _make_claims()
        app.dependency_overrides[get_cache_redis] = lambda: mock_redis
        app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
        app.dependency_overrides[get_session] = lambda: mock_session

        with TestClient(app) as c:
            resp = c.patch(
                f"/v1/vaults/{VAULT_ID}",
                json={"consumer_metadata": {"k": "v"}},
                headers={"authorization": "Bearer fake"},
            )

        app.dependency_overrides.clear()

        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "VAULT_SEALED"

    def test_seal_already_sealed_vault_returns_409(self, mock_redis):
        """Sealing an already-SEALED vault must return 409 VAULT_ALREADY_SEALED."""
        sealed_vault = _make_vault(status="SEALED")
        sealed_sub = _make_subscription()

        mock_session = AsyncMock()
        mock_session.get = AsyncMock(return_value=sealed_vault)
        mock_session.scalar = AsyncMock(return_value=sealed_sub)
        mock_session.scalars = AsyncMock(return_value=iter([]))
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.begin = MagicMock(return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock()))

        app.dependency_overrides[require_jwt] = lambda: _make_claims()
        app.dependency_overrides[get_cache_redis] = lambda: mock_redis
        app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
        app.dependency_overrides[get_session] = lambda: mock_session

        with TestClient(app) as c:
            resp = c.post(
                f"/v1/vaults/{VAULT_ID}/seal",
                json={},
                headers={"authorization": "Bearer fake"},
            )

        app.dependency_overrides.clear()

        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "VAULT_ALREADY_SEALED"


# ---------------------------------------------------------------------------
# Gate 2 — subscription authorization (spec §4.1)
# ---------------------------------------------------------------------------

class TestGate2:
    def test_no_subscription_returns_403(self, mock_redis):
        """A valid JWT but no matching subscription → 403 SUBSCRIPTION_NOT_AUTHORIZED."""
        vault = _make_vault()

        mock_session = AsyncMock()
        mock_session.get = AsyncMock(return_value=vault)
        mock_session.scalar = AsyncMock(return_value=None)  # subscription not found

        app.dependency_overrides[require_jwt] = lambda: _make_claims()
        app.dependency_overrides[get_cache_redis] = lambda: mock_redis
        app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
        app.dependency_overrides[get_session] = lambda: mock_session

        with TestClient(app) as c:
            resp = c.get(
                f"/v1/vaults/{VAULT_ID}",
                headers={"authorization": "Bearer fake"},
            )

        app.dependency_overrides.clear()

        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "SUBSCRIPTION_NOT_AUTHORIZED"

    def test_gate2_skipped_for_post_vaults(self, mock_redis):
        """POST /v1/vaults does not enforce Gate 2 (vault doesn't exist yet)."""
        # session.scalar returns None (no existing vault) so a new one would be created
        # We just verify no 403 SUBSCRIPTION_NOT_AUTHORIZED is returned
        mock_session = AsyncMock()
        mock_session.scalar = AsyncMock(return_value=None)
        mock_session.scalars = AsyncMock(return_value=iter([]))
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.begin = MagicMock(return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock()))

        app.dependency_overrides[require_jwt] = lambda: _make_claims()
        app.dependency_overrides[get_cache_redis] = lambda: mock_redis
        app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
        app.dependency_overrides[get_session] = lambda: mock_session

        with TestClient(app, raise_server_exceptions=False) as c:
            resp = c.post(
                "/v1/vaults",
                json={"anchor_id": str(ANCHOR_ID)},
                headers={"authorization": "Bearer fake"},
            )

        app.dependency_overrides.clear()

        # 403 SUBSCRIPTION_NOT_AUTHORIZED should NOT appear
        if resp.status_code == 403:
            assert resp.json().get("error", {}).get("code") != "SUBSCRIPTION_NOT_AUTHORIZED"


# ---------------------------------------------------------------------------
# No unseal endpoint (spec §3.4 — absolute)
# ---------------------------------------------------------------------------

class TestNoUnsealEndpoint:
    def test_unseal_endpoint_does_not_exist(self, client):
        """POST /v1/vaults/{id}/unseal must return 404 — the endpoint does not exist."""
        resp = client.post(
            f"/v1/vaults/{VAULT_ID}/unseal",
            json={},
            headers={"authorization": "Bearer fake"},
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Scope enforcement (Gate 1 — spec §10.7)
# ---------------------------------------------------------------------------

class TestScopeEnforcement:
    def test_insufficient_scope_returns_403(self, mock_redis):
        """A JWT without vault:read scope should get 403 INSUFFICIENT_SCOPE on GET /vaults/{id}."""
        limited_claims = _make_claims(scopes={"vault:create"})

        mock_session = AsyncMock()
        mock_session.get = AsyncMock(return_value=_make_vault())
        mock_session.scalar = AsyncMock(return_value=_make_subscription())

        app.dependency_overrides[require_jwt] = lambda: limited_claims
        app.dependency_overrides[get_cache_redis] = lambda: mock_redis
        app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis
        app.dependency_overrides[get_session] = lambda: mock_session

        with TestClient(app) as c:
            resp = c.get(
                f"/v1/vaults/{VAULT_ID}",
                headers={"authorization": "Bearer fake"},
            )

        app.dependency_overrides.clear()

        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "INSUFFICIENT_SCOPE"
