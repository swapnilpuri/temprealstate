"""Parse request handling (spec §15). VaultCore creates the record and publishes
ParseRequested — the Parse Engine auto-subscribes to trigger the actual job (Principle 03:
Parse Engine is never called directly).
"""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.core.auth import JWTClaims
from app.db.models.artifact import Artifact, ArtifactStatus
from app.db.models.parse_request import ParseRequest
from app.db.models.vault import Vault, VaultAuditLog
from app.events.publisher import EventEnvelope, publish


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


class ParseRequestService:
    def __init__(self, session: AsyncSession, event_bus: Redis) -> None:
        self._session = session
        self._event_bus = event_bus

    async def create_parse_request(
        self,
        artifact: Artifact,
        vault: Vault,
        context_token: str,
        taxonomy_config_id: str,
        triggered_by_tag: str | None,
        claims: JWTClaims,
    ) -> ParseRequest:
        # Parse is never triggered on quarantined artifacts (spec §8 intro, Principle 03).
        if artifact.artifact_status != ArtifactStatus.ACTIVE.value:
            raise _error(409, "ARTIFACT_NOT_ACTIVE", "Parse requests require an ACTIVE artifact")

        now = datetime.now(UTC)
        parse_request = ParseRequest(
            artifact_id=artifact.artifact_id,
            vault_id=vault.vault_id,
            context_token=context_token,
            taxonomy_config_id=taxonomy_config_id,
            requested_by=claims.audit_actor_id,
            requested_at=now,
            triggered_by_tag=triggered_by_tag,
            status="PENDING",
        )
        self._session.add(parse_request)

        self._session.add(VaultAuditLog(
            vault_id=vault.vault_id,
            audit_actor_id=claims.audit_actor_id,
            event_type="PARSE_REQUESTED",
            artifact_id=artifact.artifact_id,
            event_data={
                "context_token": context_token,
                "taxonomy_config_id": taxonomy_config_id,
                "triggered_by_tag": triggered_by_tag,
            },
            occurred_at=now,
        ))

        await self._session.commit()

        await publish(
            EventEnvelope(
                event_type="ParseRequested",
                vault_id=vault.vault_id,
                artifact_id=artifact.artifact_id,
                audit_actor_id=claims.audit_actor_id,
                payload={
                    "artifact_id": str(artifact.artifact_id),
                    "parse_request_id": str(parse_request.request_id),
                    "taxonomy_config_id": taxonomy_config_id,
                    "effective_ingress_context": artifact.effective_ingress_context,
                },
            ),
            self._event_bus,
        )

        return parse_request

    async def list_parse_requests(self, artifact_id: uuid.UUID) -> list[ParseRequest]:
        rows = await self._session.scalars(
            select(ParseRequest).where(ParseRequest.artifact_id == artifact_id)
        )
        return list(rows)
