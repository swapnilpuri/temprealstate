"""SMTP routing resolution algorithm — spec §5.3 (5-step ordered lookup).

Called by the SMTP ingress handler (Phase C SES integration) to resolve an inbound
email recipient slug to a vault and routing decision. Returns None on Step 5 (no match).

Spec drift: Step 4 "account context" is implemented as a platform-wide search for any
vault with consumer_metadata @> '{"catchall_enabled": true}' since "account context"
is not defined in the spec. Logged in SPEC_DRIFT_LOG entry #6.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.artifact import AliasStatus, IngressAlias
from app.db.models.vault import Vault


@dataclass
class SmtpRouteResult:
    """Outcome of the SMTP routing resolution algorithm."""
    vault_id: uuid.UUID
    ingress_context: str | None        # None for base slug hits
    quarantine_immediately: bool       # True → skip security gate, go directly to quarantine
    quarantine_reason: str | None      # set when quarantine_immediately=True
    alias_id: uuid.UUID | None         # set for alias-routed artifacts


async def resolve_smtp_route(
    prefix: str,
    session: AsyncSession,
) -> SmtpRouteResult | None:
    """Resolve an inbound SMTP recipient slug prefix to a routing result.

    Steps execute in strict order, stopping at the first match (spec §5.3).
    Returns None if no match (Step 5 — reject at SMTP, no artifact created).
    """
    # Step 1: ACTIVE alias match
    active_alias = await session.scalar(
        select(IngressAlias).where(
            IngressAlias.alias_slug == prefix,
            IngressAlias.status == AliasStatus.ACTIVE.value,
        )
    )
    if active_alias is not None:
        return SmtpRouteResult(
            vault_id=active_alias.vault_id,
            ingress_context=active_alias.context_token,
            quarantine_immediately=False,
            quarantine_reason=None,
            alias_id=active_alias.alias_id,
        )

    # Step 2: INACTIVE alias match → skip security gate, direct to quarantine
    inactive_alias = await session.scalar(
        select(IngressAlias).where(
            IngressAlias.alias_slug == prefix,
            IngressAlias.status == AliasStatus.INACTIVE.value,
        )
    )
    if inactive_alias is not None:
        return SmtpRouteResult(
            vault_id=inactive_alias.vault_id,
            ingress_context=inactive_alias.context_token,
            quarantine_immediately=True,
            quarantine_reason="ALIAS_INACTIVE",
            alias_id=inactive_alias.alias_id,
        )

    # Step 3: base vault email_slug match
    vault_by_slug = await session.scalar(
        select(Vault).where(Vault.email_slug == prefix)
    )
    if vault_by_slug is not None:
        return SmtpRouteResult(
            vault_id=vault_by_slug.vault_id,
            ingress_context=None,
            quarantine_immediately=False,
            quarantine_reason=None,
            alias_id=None,
        )

    # Step 4: account-level catchall (spec drift — see module docstring)
    catchall_vault = await session.scalar(
        select(Vault).where(
            Vault.consumer_metadata.op("@>")({"catchall_enabled": True})
        )
    )
    if catchall_vault is not None:
        return SmtpRouteResult(
            vault_id=catchall_vault.vault_id,
            ingress_context="UNRESOLVED",
            quarantine_immediately=True,
            quarantine_reason="UNRESOLVED_CONTEXT",
            alias_id=None,
        )

    # Step 5: no match — caller rejects at SMTP
    return None


def is_trusted_sender(sender_address: str, patterns: list[str]) -> bool:
    """Check if a sender address matches any trusted sender pattern.

    Patterns are exact email addresses or @domain.com suffix patterns (spec §16).
    """
    sender_lower = sender_address.lower()
    for pattern in patterns:
        p = pattern.lower()
        if p.startswith("@"):
            # domain suffix match: sender must end with @domain.com
            if sender_lower.endswith(p):
                return True
        else:
            if sender_lower == p:
                return True
    return False
