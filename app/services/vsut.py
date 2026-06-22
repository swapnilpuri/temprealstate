"""VSUT token validation — spec §6.4 (all 7 steps).

VSUT = Vault Secure Upload Token, issued by GateKeeper for tokenised upload URLs.
Max TTL: 30 days. Revocation checked via Redis key gatekeeper:revoked:vsut:{jti}.
"""

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from redis.asyncio import Redis

from app.core.auth import _decode_rs256, _fetch_jwks
from app.core.config import settings


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


@dataclass
class VSUTClaims:
    vault_id: uuid.UUID
    context_token: str
    jti: str
    audit_actor_id: uuid.UUID | None  # pseudonymous; None if sub claim absent


async def validate_vsut(
    token: str,
    target_vault_id: uuid.UUID,
    redis: Redis,
) -> VSUTClaims:
    """Validate VSUT token per spec §6.4 steps 2–7.

    Step 1 (extract token from request) is caller's responsibility.
    """
    # Step 2: fetch GK JWKS (same source as OAuth, same 15-min cache)
    keys = await _fetch_jwks(settings.gatekeeper_jwks_url, redis)

    # Step 3: validate RS256 signature
    try:
        payload = _decode_rs256(token, keys, settings.gatekeeper_audience, settings.gatekeeper_issuer)
    except HTTPException:
        raise _error(401, "INVALID_TOKEN", "VSUT token RS256 signature validation failed (spec §6.4 step 3)")

    # Step 4: validate claims — exp/iss/aud handled by _decode_rs256, check allowed_operation
    if payload.get("allowed_operation") != "UPLOAD":
        raise _error(401, "INVALID_TOKEN", "VSUT token allowed_operation must be 'UPLOAD' (spec §6.4 step 4)")

    jti: str | None = payload.get("jti")
    if not jti:
        raise _error(401, "INVALID_TOKEN", "VSUT token missing jti claim (spec §6.4 step 4)")

    # Step 5: validate vault_id matches target
    raw_vid = payload.get("vault_id")
    if not raw_vid:
        raise _error(401, "INVALID_TOKEN", "VSUT token missing vault_id claim (spec §6.4 step 5)")
    try:
        token_vault_id = uuid.UUID(str(raw_vid))
    except ValueError:
        raise _error(401, "INVALID_TOKEN", "VSUT token vault_id is malformed (spec §6.4 step 5)")

    if token_vault_id != target_vault_id:
        raise _error(403, "VAULT_MISMATCH", "VSUT token vault_id does not match target vault (spec §6.4 step 5)")

    # Step 6: Redis revocation check
    if await redis.exists(f"gatekeeper:revoked:vsut:{jti}"):
        raise _error(401, "TOKEN_REVOKED", "VSUT token has been revoked (spec §6.4 step 6)")

    # Step 7: extract context_token — REQUIRED
    context_token: str | None = payload.get("context_token")
    if not context_token:
        raise _error(400, "MISSING_CONTEXT_TOKEN", "VSUT token must include context_token claim (spec §6.4 step 7)")

    audit_actor_id: uuid.UUID | None = None
    if sub := payload.get("sub"):
        try:
            audit_actor_id = uuid.UUID(str(sub))
        except ValueError:
            pass

    return VSUTClaims(
        vault_id=token_vault_id,
        context_token=context_token,
        jti=str(jti),
        audit_actor_id=audit_actor_id,
    )
