"""Tests for SMTP routing resolution algorithm (spec §5.3) and trusted sender check (spec §16)."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.smtp_router import SmtpRouteResult, is_trusted_sender, resolve_smtp_route


# ---------------------------------------------------------------------------
# Trusted sender helper tests (pure function, no DB)
# ---------------------------------------------------------------------------

def test_trusted_sender_exact_match():
    assert is_trusted_sender("sender@example.com", ["sender@example.com"]) is True


def test_trusted_sender_domain_match():
    assert is_trusted_sender("anyone@trustedcorp.com", ["@trustedcorp.com"]) is True


def test_trusted_sender_domain_no_match():
    assert is_trusted_sender("anyone@other.com", ["@trustedcorp.com"]) is False


def test_trusted_sender_case_insensitive():
    assert is_trusted_sender("SENDER@EXAMPLE.COM", ["sender@example.com"]) is True
    assert is_trusted_sender("user@DOMAIN.COM", ["@domain.com"]) is True


def test_trusted_sender_empty_patterns():
    assert is_trusted_sender("anyone@anywhere.com", []) is False


def test_trusted_sender_exact_not_domain_prefix():
    # "example.com" without leading "@" must be exact match only
    assert is_trusted_sender("user@example.com", ["example.com"]) is False


# ---------------------------------------------------------------------------
# SMTP routing algorithm tests (spec §5.3)
# ---------------------------------------------------------------------------

def _make_alias(alias_slug, vault_id, context_token, status="ACTIVE"):
    alias = MagicMock()
    alias.alias_slug = alias_slug
    alias.vault_id = vault_id
    alias.context_token = context_token
    alias.status = status
    alias.alias_id = uuid.uuid4()
    return alias


def _make_vault(email_slug, vault_id):
    vault = MagicMock()
    vault.email_slug = email_slug
    vault.vault_id = vault_id
    vault.consumer_metadata = None
    return vault


def _mock_session_all_none():
    """Session where all lookups return None."""
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    return session


@pytest.mark.anyio
async def test_step1_active_alias_match():
    """Step 1: ACTIVE alias found → route to vault, no quarantine."""
    vault_id = uuid.uuid4()
    alias = _make_alias("my-alias", vault_id, "ctx-token-1", status="ACTIVE")

    session = MagicMock()
    session.scalar = AsyncMock(return_value=alias)

    result = await resolve_smtp_route("my-alias", session)

    assert result is not None
    assert result.vault_id == vault_id
    assert result.ingress_context == "ctx-token-1"
    assert result.quarantine_immediately is False
    assert result.quarantine_reason is None
    assert result.alias_id == alias.alias_id


@pytest.mark.anyio
async def test_step2_inactive_alias_quarantines_immediately():
    """Step 2: INACTIVE alias found → skip security gate, quarantine with ALIAS_INACTIVE."""
    vault_id = uuid.uuid4()
    active_alias = None  # step 1 miss
    inactive_alias = _make_alias("old-alias", vault_id, "ctx-old", status="INACTIVE")

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[active_alias, inactive_alias])

    result = await resolve_smtp_route("old-alias", session)

    assert result is not None
    assert result.vault_id == vault_id
    assert result.quarantine_immediately is True
    assert result.quarantine_reason == "ALIAS_INACTIVE"
    assert result.ingress_context == "ctx-old"


@pytest.mark.anyio
async def test_step3_base_slug_match():
    """Step 3: no alias, vault base slug match → route to vault, no context."""
    vault_id = uuid.uuid4()
    vault = _make_vault("my-vault-slug", vault_id)

    session = MagicMock()
    # Step 1 miss, step 2 miss, step 3 hit
    session.scalar = AsyncMock(side_effect=[None, None, vault])

    result = await resolve_smtp_route("my-vault-slug", session)

    assert result is not None
    assert result.vault_id == vault_id
    assert result.ingress_context is None
    assert result.quarantine_immediately is False
    assert result.alias_id is None


@pytest.mark.anyio
async def test_step4_catchall_vault():
    """Step 4: no alias, no slug match, catchall vault exists → UNRESOLVED_CONTEXT quarantine."""
    catchall_vault_id = uuid.uuid4()
    catchall_vault = _make_vault("catchall-slug", catchall_vault_id)
    catchall_vault.consumer_metadata = {"catchall_enabled": True}

    session = MagicMock()
    # Step 1 miss, step 2 miss, step 3 miss, step 4 hit
    session.scalar = AsyncMock(side_effect=[None, None, None, catchall_vault])

    result = await resolve_smtp_route("unknown-prefix", session)

    assert result is not None
    assert result.vault_id == catchall_vault_id
    assert result.ingress_context == "UNRESOLVED"
    assert result.quarantine_immediately is True
    assert result.quarantine_reason == "UNRESOLVED_CONTEXT"


@pytest.mark.anyio
async def test_step5_no_match_returns_none():
    """Step 5: no match at all → returns None (SMTP reject, no artifact)."""
    session = _mock_session_all_none()

    result = await resolve_smtp_route("totally-unknown", session)

    assert result is None


@pytest.mark.anyio
async def test_step1_takes_priority_over_inactive():
    """Step 1 ACTIVE alias match is found first — step 2 is never reached."""
    vault_id = uuid.uuid4()
    active_alias = _make_alias("shared-slug", vault_id, "ctx-active", status="ACTIVE")

    session = MagicMock()
    session.scalar = AsyncMock(return_value=active_alias)

    result = await resolve_smtp_route("shared-slug", session)

    assert result.quarantine_immediately is False
    assert result.ingress_context == "ctx-active"
