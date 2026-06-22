"""Tests for access group templates (spec §10.3-§10.6).

Critical spec assertions verified:
  - Two-tier PLATFORM/CONSUMER isolation: a CONSUMER template owned by another app -> 403
    TEMPLATE_NOT_ACCESSIBLE (spec §10.5), both on direct get and on clone-from-source.
  - PLATFORM templates require vault:template-admin to modify/deactivate.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.auth import JWTClaims
from app.db.models.access_group import AccessGroupTemplate
from app.services.template import TemplateService

_APP_ID = uuid.UUID("00000000-0000-0000-0006-000000000001")
_OTHER_APP_ID = uuid.UUID("00000000-0000-0000-0006-000000000002")
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0006-000000000003")
_TEMPLATE_ID = uuid.UUID("00000000-0000-0000-0006-000000000004")


def _make_claims(scopes=frozenset({"vault:admin"}), app_id=_APP_ID):
    return JWTClaims(audit_actor_id=_ACTOR_ID, app_id=app_id, subscription_id="sub-1", scopes=set(scopes), raw={})


def _make_template(scope="CONSUMER", owner_app_id=_OTHER_APP_ID, is_active=True):
    t = MagicMock(spec=AccessGroupTemplate)
    t.template_id = _TEMPLATE_ID
    t.template_name = "Other App's Template"
    t.template_scope = scope
    t.owner_app_id = owner_app_id
    t.cloned_from_template_id = None
    t.created_at = datetime.now(UTC)
    t.is_active = is_active
    return t


@pytest.mark.anyio
async def test_get_consumer_template_owned_by_other_app_returns_403():
    template = _make_template(scope="CONSUMER", owner_app_id=_OTHER_APP_ID)
    session = AsyncMock()
    session.get = AsyncMock(return_value=template)
    service = TemplateService(session)

    with pytest.raises(HTTPException) as exc_info:
        await service.get_template(_TEMPLATE_ID, _make_claims(app_id=_APP_ID))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["error"]["code"] == "TEMPLATE_NOT_ACCESSIBLE"


@pytest.mark.anyio
async def test_get_platform_template_is_accessible_to_any_app():
    template = _make_template(scope="PLATFORM", owner_app_id=None)
    session = AsyncMock()
    session.get = AsyncMock(return_value=template)
    service = TemplateService(session)

    result = await service.get_template(_TEMPLATE_ID, _make_claims(app_id=_APP_ID))
    assert result is template


@pytest.mark.anyio
async def test_clone_consumer_template_owned_by_other_app_returns_403():
    source = _make_template(scope="CONSUMER", owner_app_id=_OTHER_APP_ID)
    session = AsyncMock()
    session.get = AsyncMock(return_value=source)
    service = TemplateService(session)

    with pytest.raises(HTTPException) as exc_info:
        await service.clone_template(_TEMPLATE_ID, "My Clone", _make_claims(app_id=_APP_ID))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["error"]["code"] == "TEMPLATE_NOT_ACCESSIBLE"


@pytest.mark.anyio
async def test_deactivate_platform_template_rejected():
    template = _make_template(scope="PLATFORM", owner_app_id=None)
    session = AsyncMock()
    session.get = AsyncMock(return_value=template)
    service = TemplateService(session)

    with pytest.raises(HTTPException) as exc_info:
        await service.deactivate_template(_TEMPLATE_ID, _make_claims(scopes={"vault:admin"}))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["error"]["code"] == "PLATFORM_TEMPLATE_PROTECTED"


@pytest.mark.anyio
async def test_create_template_without_template_admin_scope_creates_consumer_scope():
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    service = TemplateService(session)

    template = await service.create_template("My Template", [], _make_claims(scopes={"vault:admin"}))

    assert template.template_scope == "CONSUMER"
    assert template.owner_app_id == _APP_ID


@pytest.mark.anyio
async def test_create_template_with_template_admin_scope_creates_platform_scope():
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    service = TemplateService(session)

    template = await service.create_template(
        "Platform Template", [], _make_claims(scopes={"vault:admin", "vault:template-admin"}),
    )

    assert template.template_scope == "PLATFORM"
    assert template.owner_app_id is None


@pytest.mark.anyio
async def test_create_template_writes_audit_row_with_null_vault_id():
    """TEMPLATE_CREATED must actually land in vc.vault_audit_log with vault_id=NULL — this was a
    spec contradiction (vault_id was NOT NULL) caught and fixed via a Phase E migration."""
    from app.db.models.vault import VaultAuditLog

    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    service = TemplateService(session)

    await service.create_template("My Template", [], _make_claims(scopes={"vault:admin"}))

    audit_rows = [call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], VaultAuditLog)]
    assert len(audit_rows) == 1
    assert audit_rows[0].event_type == "TEMPLATE_CREATED"
    assert audit_rows[0].vault_id is None
