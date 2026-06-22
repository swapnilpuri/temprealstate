"""Parse request endpoints (spec §15, §18.2).

POST /v1/artifacts/{id}/parse-requests — vault:admin
GET  /v1/artifacts/{id}/parse-requests — vault:read
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas.parse_request import CreateParseRequestRequest, ParseRequestResponse
from app.core.deps import get_event_bus_redis, require_artifact_scope
from app.db.session import get_session
from app.services.parse_request import ParseRequestService

router = APIRouter(tags=["parse-requests"])


def _to_response(pr) -> ParseRequestResponse:
    return ParseRequestResponse(
        request_id=pr.request_id,
        artifact_id=pr.artifact_id,
        vault_id=pr.vault_id,
        context_token=pr.context_token,
        taxonomy_config_id=pr.taxonomy_config_id,
        requested_by=pr.requested_by,
        requested_at=pr.requested_at,
        triggered_by_tag=pr.triggered_by_tag,
        status=pr.status,
    )


@router.post("/artifacts/{artifact_id}/parse-requests", response_model=ParseRequestResponse, status_code=201)
async def create_parse_request(
    body: CreateParseRequestRequest,
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:admin"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = ParseRequestService(session, event_bus)
    parse_request = await service.create_parse_request(
        artifact=artifact,
        vault=vault,
        context_token=body.context_token,
        taxonomy_config_id=body.taxonomy_config_id,
        triggered_by_tag=body.triggered_by_tag,
        claims=claims,
    )
    return _to_response(parse_request)


@router.get("/artifacts/{artifact_id}/parse-requests", response_model=list[ParseRequestResponse])
async def list_parse_requests(
    artifact_vault_claims: Annotated[tuple, Depends(require_artifact_scope("vault:read"))],
    session: AsyncSession = Depends(get_session),
    event_bus: Redis = Depends(get_event_bus_redis),
):
    artifact, vault, claims = artifact_vault_claims
    service = ParseRequestService(session, event_bus)
    requests = await service.list_parse_requests(artifact.artifact_id)
    return [_to_response(r) for r in requests]
