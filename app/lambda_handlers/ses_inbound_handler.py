"""AWS SES inbound email Lambda handler — Phase C SES integration (spec §5.3, §6.1, §20).

Receipt rule shape assumed: SES "S3" action stores the raw MIME message at
`{ses_inbox_prefix}{mail.messageId}` in `ses_inbox_bucket`, followed by a "Lambda" action that
invokes this handler synchronously with the standard SES Lambda event
(`Records[].ses.mail` / `Records[].ses.receipt`). This module owns no AWS infrastructure
provisioning — only the processing logic invoked once that infra exists.

Each email becomes a parent artifact (the raw .eml) plus one child artifact per attachment,
with `parent_artifact_id` set on the children (spec §7.1). All parts of one email pass through
the *same* SMTP routing result, since routing is resolved once per recipient (spec §5.3).
"""

import asyncio
import email
import logging
from typing import Any

import boto3
import redis.asyncio as aioredis

from app.core.config import settings
from app.db.models.vault import Vault
from app.db.session import async_session
from app.services.ingress import IngressService
from app.services.s3 import S3Service
from app.services.security_gate import ClamAVScanner
from app.services.smtp_router import resolve_smtp_route

logger = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Synchronous Lambda entrypoint."""
    return asyncio.run(_handle_async(event))


async def _handle_async(event: dict[str, Any]) -> dict[str, Any]:
    s3_raw = boto3.client("s3", region_name=settings.aws_region)
    event_bus = aioredis.from_url(settings.event_bus_redis_url, decode_responses=True)
    s3 = S3Service()
    clamav = ClamAVScanner(settings.clamd_host, settings.clamd_port)

    processed = 0
    try:
        async with async_session() as session:
            for record in event.get("Records", []):
                try:
                    await _process_record(record, session, s3_raw, event_bus, s3, clamav)
                    processed += 1
                except Exception:
                    message_id = record.get("ses", {}).get("mail", {}).get("messageId", "?")
                    logger.exception("Failed to process SES record messageId=%s", message_id)
    finally:
        await event_bus.aclose()

    return {"status": "ok", "processed": processed}


async def _process_record(record, session, s3_raw, event_bus, s3, clamav) -> None:
    ses = record["ses"]
    mail = ses["mail"]
    receipt = ses["receipt"]
    message_id = mail["messageId"]

    recipients = receipt.get("recipients", [])
    if not recipients:
        logger.warning("SES message %s has no recipients — dropping", message_id)
        return

    prefix = recipients[0].lower().split("@", 1)[0]

    route = await resolve_smtp_route(prefix, session)
    if route is None:
        # Step 5 of spec §5.3 — no match. Reject at SMTP boundary; no artifact created.
        logger.info("SES message %s: no routing match for prefix '%s' — dropping", message_id, prefix)
        return

    vault = await session.get(Vault, route.vault_id)
    if vault is None:
        logger.error("SES message %s: routed vault %s not found", message_id, route.vault_id)
        return

    raw_key = f"{settings.ses_inbox_prefix}{message_id}"
    raw_bytes = await asyncio.to_thread(
        lambda: s3_raw.get_object(Bucket=settings.ses_inbox_bucket, Key=raw_key)["Body"].read()
    )

    sender_address = mail.get("source", "").lower()
    parsed = email.message_from_bytes(raw_bytes)
    subject = parsed.get("Subject") or "message"

    ingress = IngressService(session, event_bus, s3, clamav)

    parent = await ingress.ingest_smtp_artifact(
        vault=vault,
        route=route,
        data=raw_bytes,
        original_filename=f"{subject}.eml",
        sender_address=sender_address,
    )

    for part in parsed.walk():
        filename = part.get_filename()
        if not filename:
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        await ingress.ingest_smtp_artifact(
            vault=vault,
            route=route,
            data=payload,
            original_filename=filename,
            sender_address=sender_address,
            parent_artifact_id=parent.artifact_id,
        )
