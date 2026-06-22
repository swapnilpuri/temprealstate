"""Event Bus publisher — VaultCore is publish-only, never a subscriber (spec §13).

Phase 1 transport: Redis Streams on oneestateos-cache (EVENT_BUS_REDIS_URL).
Stream key = vault_id (string) — events for a vault arrive in order (spec §13.1).

Publish AFTER the owning DB transaction commits (spec §13.3).
A publish failure must never roll back an already-committed transaction — retry asynchronously.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis

from app.core.config import settings

logger = logging.getLogger(__name__)

PUBLISHER_NAME = "vaultcore"


class EventEnvelope:
    """Standard VaultCore event envelope (spec §13.1)."""

    def __init__(
        self,
        event_type: str,
        vault_id: uuid.UUID,
        payload: dict[str, Any],
        artifact_id: uuid.UUID | None = None,
        audit_actor_id: uuid.UUID | None = None,
        trace_id: uuid.UUID | None = None,
    ) -> None:
        self.event_id = uuid.uuid4()
        self.event_type = event_type
        self.schema_version = settings.event_bus_schema_version
        self.publisher = PUBLISHER_NAME
        self.occurred_at = datetime.now(UTC)
        self.trace_id = trace_id or uuid.uuid4()
        self.vault_id = vault_id
        self.artifact_id = artifact_id
        self.audit_actor_id = audit_actor_id
        self.payload = payload


async def publish(envelope: EventEnvelope, redis: Redis) -> None:
    """Publish an event envelope to the vault_id-keyed Redis Stream (spec §13).

    Failures are logged but do not raise — a publish failure must never roll back
    an already-committed DB transaction (spec §13.3).
    """
    stream_key = str(envelope.vault_id)
    fields: dict[str, str] = {
        "event_id": str(envelope.event_id),
        "event_type": envelope.event_type,
        "schema_version": envelope.schema_version,
        "publisher": envelope.publisher,
        "occurred_at": envelope.occurred_at.isoformat(),
        "trace_id": str(envelope.trace_id),
        "vault_id": str(envelope.vault_id),
        "artifact_id": str(envelope.artifact_id) if envelope.artifact_id else "",
        "audit_actor_id": str(envelope.audit_actor_id) if envelope.audit_actor_id else "",
        "payload": json.dumps(envelope.payload),
    }
    try:
        await redis.xadd(stream_key, fields)
    except Exception:
        logger.exception(
            "Event publication failed for %s vault=%s event_id=%s — will need async retry",
            envelope.event_type,
            envelope.vault_id,
            envelope.event_id,
        )
