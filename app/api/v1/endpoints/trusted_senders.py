"""Trusted sender whitelist endpoints (spec §16, §18.2).

POST   /v1/vaults/{id}/trusted-senders          — vault:admin
GET    /v1/vaults/{id}/trusted-senders          — vault:read
DELETE /v1/vaults/{id}/trusted-senders/{id}     — vault:admin
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.trusted_sender import AddTrustedSenderRequest, TrustedSenderResponse
from app.core.deps import require_vault_scope
from app.db.session import get_session
from app.services.trusted_sender import TrustedSenderService

router = APIRouter(tags=["trusted-senders"])


def _to_response(entry) -> TrustedSenderResponse:
    return TrustedSenderResponse(
        whitelist_id=entry.whitelist_id,
        vault_id=entry.vault_id,
        sender_pattern=entry.sender_pattern,
        added_by=entry.added_by,
        added_at=entry.added_at,
    )


@router.post("/vaults/{vault_id}/trusted-senders", response_model=TrustedSenderResponse, status_code=201)
async def add_trusted_sender(
    body: AddTrustedSenderRequest,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    vault, claims = vault_and_claims
    service = TrustedSenderService(session)
    entry = await service.add(vault, body.sender_pattern, claims)
    return _to_response(entry)


@router.get("/vaults/{vault_id}/trusted-senders", response_model=list[TrustedSenderResponse])
async def list_trusted_senders(
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
):
    vault, _ = vault_and_claims
    service = TrustedSenderService(session)
    entries = await service.list(vault.vault_id)
    return [_to_response(e) for e in entries]


@router.delete("/vaults/{vault_id}/trusted-senders/{whitelist_id}", status_code=204)
async def remove_trusted_sender(
    whitelist_id: uuid.UUID,
    vault_and_claims: Annotated[tuple, Depends(require_vault_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
):
    vault, claims = vault_and_claims
    service = TrustedSenderService(session)
    await service.remove(vault, whitelist_id, claims)
