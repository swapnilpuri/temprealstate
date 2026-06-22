"""Tests for ingress alias CRUD (spec §5.1, §18.2)."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.auth import JWTClaims
from app.core.deps import get_event_bus_redis, get_cache_redis, get_session, require_jwt
from app.db.models.vault import Vault, VaultSubscription, SubscriptionStatus


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_VAULT_ID = uuid.UUID("00000000-0000-0000-0001-000000000001")
_ALIAS_ID = uuid.uuid4()
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0001-000000000002")
_APP_ID = uuid.UUID("00000000-0000-0000-0001-000000000003")
_SUB_ID = "sub-alias-test"


def _make_claims(scopes=frozenset({"vault:admin", "vault:read", "vault:write"})):
    return JWTClaims(
        audit_actor_id=_ACTOR_ID,
        app_id=_APP_ID,
        subscription_id=_SUB_ID,
        scopes=set(scopes),
        raw={},
    )


def _make_vault(status="OPERATIONAL"):
    v = Vault()
    v.vault_id = _VAULT_ID
    v.vault_status = status
    v.email_slug = "test-vault"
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


def _make_alias(slug="my-alias", status="ACTIVE"):
    a = MagicMock()
    a.alias_id = _ALIAS_ID
    a.vault_id = _VAULT_ID
    a.alias_slug = slug
    a.context_token = "ctx-token"
    a.status = status
    a.created_at = datetime.now(UTC)
    a.deactivated_at = None
    return a


@pytest.fixture
def mock_redis():
    r = AsyncMock()
    r.xadd = AsyncMock(return_value=b"1-0")
    return r


@pytest.fixture
def client(mock_redis):
    """TestClient overriding require_jwt, session, and Redis.

    session.scalar returns an ACTIVE subscription so Gate 2 passes for all tests
    that don't specifically need it to fail.
    """
    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=_make_vault())
    mock_session.scalar = AsyncMock(return_value=_make_subscription())
    mock_session.scalars = AsyncMock(return_value=iter([]))
    mock_session.add = MagicMock()
    mock_session.delete = AsyncMock()
    mock_session.commit = AsyncMock()

    app.dependency_overrides[require_jwt] = lambda: _make_claims()
    app.dependency_overrides[get_session] = lambda: mock_session
    app.dependency_overrides[get_cache_redis] = lambda: mock_redis
    app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis

    with TestClient(app, raise_server_exceptions=True) as c:
        yield c, mock_session

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# POST /v1/vaults/{id}/aliases
# ---------------------------------------------------------------------------

def test_create_alias_returns_201(client):
    c, _ = client
    alias = _make_alias()

    with patch("app.services.alias.AliasService.create_alias", AsyncMock(return_value=alias)):
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/aliases",
            json={"alias_slug": "my-alias", "context_token": "ctx-token"},
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 201
    body = resp.json()
    assert body["alias_slug"] == "my-alias"
    assert body["status"] == "ACTIVE"


def test_create_alias_slug_too_short_returns_422(client):
    c, _ = client
    resp = c.post(
        f"/v1/vaults/{_VAULT_ID}/aliases",
        json={"alias_slug": "ab", "context_token": "ctx"},
        headers={"authorization": "Bearer fake"},
    )
    assert resp.status_code == 422


def test_create_alias_on_sealed_vault_returns_409(mock_redis):
    """Creating an alias on a SEALED vault returns 409 VAULT_SEALED."""
    sealed_vault = _make_vault(status="SEALED")

    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=sealed_vault)
    mock_session.scalar = AsyncMock(return_value=_make_subscription())
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    app.dependency_overrides[require_jwt] = lambda: _make_claims()
    app.dependency_overrides[get_session] = lambda: mock_session
    app.dependency_overrides[get_cache_redis] = lambda: mock_redis
    app.dependency_overrides[get_event_bus_redis] = lambda: mock_redis

    with TestClient(app) as c:
        resp = c.post(
            f"/v1/vaults/{_VAULT_ID}/aliases",
            json={"alias_slug": "some-slug", "context_token": "ctx"},
            headers={"authorization": "Bearer fake"},
        )

    app.dependency_overrides.clear()

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "VAULT_SEALED"


# ---------------------------------------------------------------------------
# GET /v1/vaults/{id}/aliases
# ---------------------------------------------------------------------------

def test_list_aliases_returns_empty(client):
    c, _ = client

    with patch("app.services.alias.AliasService.list_aliases", AsyncMock(return_value=[])):
        resp = c.get(
            f"/v1/vaults/{_VAULT_ID}/aliases",
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 200
    assert resp.json() == []


def test_list_aliases_returns_items(client):
    c, _ = client
    alias = _make_alias()

    with patch("app.services.alias.AliasService.list_aliases", AsyncMock(return_value=[alias])):
        resp = c.get(
            f"/v1/vaults/{_VAULT_ID}/aliases",
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["alias_slug"] == "my-alias"


# ---------------------------------------------------------------------------
# PATCH /v1/vaults/{id}/aliases/{alias_id}
# ---------------------------------------------------------------------------

def test_patch_alias_to_inactive(client):
    c, _ = client
    deactivated = _make_alias(status="INACTIVE")
    deactivated.deactivated_at = datetime.now(UTC)

    with patch("app.services.alias.AliasService.patch_alias", AsyncMock(return_value=deactivated)):
        resp = c.patch(
            f"/v1/vaults/{_VAULT_ID}/aliases/{_ALIAS_ID}",
            json={"status": "INACTIVE"},
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 200
    assert resp.json()["status"] == "INACTIVE"


def test_patch_alias_reactivation_returns_409(client):
    """Inactive aliases cannot be re-activated (spec §5.1 — deactivation is irreversible via API)."""
    c, _ = client
    from fastapi import HTTPException

    with patch(
        "app.services.alias.AliasService.patch_alias",
        AsyncMock(side_effect=HTTPException(409, {"error": {"code": "ALIAS_ALREADY_INACTIVE", "message": "Cannot re-activate", "details": None}})),
    ):
        resp = c.patch(
            f"/v1/vaults/{_VAULT_ID}/aliases/{_ALIAS_ID}",
            json={"status": "INACTIVE"},
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "ALIAS_ALREADY_INACTIVE"


# ---------------------------------------------------------------------------
# DELETE /v1/vaults/{id}/aliases/{alias_id}
# ---------------------------------------------------------------------------

def test_delete_alias_returns_204(client):
    c, _ = client

    with patch("app.services.alias.AliasService.delete_alias", AsyncMock(return_value=None)):
        resp = c.delete(
            f"/v1/vaults/{_VAULT_ID}/aliases/{_ALIAS_ID}",
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 204


def test_delete_alias_not_found_returns_404(client):
    c, _ = client
    from fastapi import HTTPException

    with patch(
        "app.services.alias.AliasService.delete_alias",
        AsyncMock(side_effect=HTTPException(404, {"error": {"code": "ALIAS_NOT_FOUND", "message": "Not found", "details": None}})),
    ):
        resp = c.delete(
            f"/v1/vaults/{_VAULT_ID}/aliases/{uuid.uuid4()}",
            headers={"authorization": "Bearer fake"},
        )

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "ALIAS_NOT_FOUND"
