"""Tests for parse request handling (spec §15, Principle 03).

Critical spec assertion: parse is never triggered on quarantined artifacts.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact
from app.db.models.vault import Vault
from app.services.parse_request import ParseRequestService

_VAULT_ID = uuid.UUID("00000000-0000-0000-0004-000000000001")
_ARTIFACT_ID = uuid.UUID("00000000-0000-0000-0004-000000000002")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0004-000000000003")
_APP_ID = uuid.UUID("00000000-0000-0000-0004-000000000004")


def _make_claims():
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=_APP_ID, subscription_id="sub-1", scopes={"vault:admin"}, raw={})


def _make_artifact(status="ACTIVE"):
    art = MagicMock(spec=Artifact)
    art.artifact_id = _ARTIFACT_ID
    art.vault_id = _VAULT_ID
    art.artifact_status = status
    art.effective_ingress_context = "ctx-1"
    return art


def _make_vault():
    v = Vault()
    v.vault_id = _VAULT_ID
    return v


@pytest.mark.anyio
async def test_parse_request_rejected_for_quarantined_artifact():
    artifact = _make_artifact(status="QUARANTINED")
    session = AsyncMock()
    service = ParseRequestService(session, AsyncMock())

    with pytest.raises(HTTPException) as exc_info:
        await service.create_parse_request(
            artifact=artifact,
            vault=_make_vault(),
            context_token="ctx",
            taxonomy_config_id="taxo-1",
            triggered_by_tag=None,
            claims=_make_claims(),
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "ARTIFACT_NOT_ACTIVE"


@pytest.mark.anyio
async def test_parse_request_created_for_active_artifact():
    artifact = _make_artifact(status="ACTIVE")
    session = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()
    event_bus = AsyncMock()
    event_bus.xadd = AsyncMock(return_value=b"1-0")

    service = ParseRequestService(session, event_bus)
    result = await service.create_parse_request(
        artifact=artifact,
        vault=_make_vault(),
        context_token="ctx",
        taxonomy_config_id="taxo-1",
        triggered_by_tag="inspection",
        claims=_make_claims(),
    )

    assert result.artifact_id == _ARTIFACT_ID
    assert result.status == "PENDING"
    assert result.taxonomy_config_id == "taxo-1"
    session.commit.assert_awaited()
    event_bus.xadd.assert_awaited_once()
