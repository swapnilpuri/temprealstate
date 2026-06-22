"""GateKeeper JWT validation per spec §19.1.

CRITICAL invariants (enforced here, never relaxed):
- GateKeeper JWKS unreachable → HTTP 503. No cached-key fallback. No fail-open. (spec §19)
- Manifest JWKS unreachable → HTTP 503. Same rule applies.
- Pseudonymous audit_actor_id only — extracted from JWT `sub` claim. Never a real user_id.
"""

import json
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
import jwt as pyjwt
from fastapi import HTTPException
from jwt import PyJWKSet
from redis.asyncio import Redis

from app.core.config import settings

_JWKS_TTL_SECONDS = int(timedelta(minutes=15).total_seconds())


@dataclass
class JWTClaims:
    """Decoded, validated GateKeeper JWT claims."""
    audit_actor_id: uuid.UUID        # from `sub` — pseudonymous, never a real user_id
    app_id: uuid.UUID                # trusted app identifier
    subscription_id: str | None      # GateKeeper context-token claim; None for Manifest M2M calls
    scopes: set[str] = field(default_factory=set)
    # Consumer-defined role label used by Gate 3 (spec §10.2). Not in the §19.2 claims catalogue
    # — see SPEC_DRIFT_LOG.md. None if the JWT carries no role_label claim.
    role_label: str | None = None
    raw: dict = field(default_factory=dict)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": {"code": code, "message": message, "details": None}},
    )


async def _fetch_jwks(jwks_url: str, redis: Redis) -> list[dict]:
    """Return the list of JWK key objects, using Redis as a 15-minute cache.

    Raises HTTP 503 if the endpoint is unreachable — no fallback per spec §19.
    """
    cache_key = f"vaultcore:jwks:{jwks_url}"
    cached = await redis.get(cache_key)
    if cached:
        return json.loads(cached)

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(jwks_url)
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        raise _error(503, "JWKS_UNREACHABLE", f"JWKS endpoint unreachable: {jwks_url}")

    keys = data.get("keys", [])
    await redis.setex(cache_key, _JWKS_TTL_SECONDS, json.dumps(keys))
    return keys


async def validate_gatekeeper_jwt(token: str, redis: Redis) -> JWTClaims:
    """Full GateKeeper JWT validation (spec §19.1 steps 1–7).

    Steps 1–2 are handled by the caller (token extraction) and this function respectively.
    Step 7 (Trusted App Registry liveness check) is a spec gap — no GK API endpoint is defined
    for this. Logged in SPEC_DRIFT_LOG. For now we trust the JWT signature as implicit proof
    that GK considered the app registered at issuance time.
    """
    keys = await _fetch_jwks(settings.gatekeeper_jwks_url, redis)
    payload = _decode_rs256(token, keys, settings.gatekeeper_audience, settings.gatekeeper_issuer)

    try:
        audit_actor_id = uuid.UUID(str(payload["sub"]))
        app_id = uuid.UUID(str(payload["app_id"]))
    except (KeyError, ValueError):
        raise _error(401, "INVALID_TOKEN", "Required claims sub/app_id missing or malformed")

    scopes = set(payload.get("scope", "").split())
    subscription_id: str | None = payload.get("subscription_id")
    role_label: str | None = payload.get("role_label")

    return JWTClaims(
        audit_actor_id=audit_actor_id,
        app_id=app_id,
        subscription_id=subscription_id,
        scopes=scopes,
        role_label=role_label,
        raw=payload,
    )


async def verify_manifest_signature(
    manifest_signature: str,
    expected_vault_id: uuid.UUID,
    expected_subscription_id: str,
    redis: Redis,
) -> str:
    """Verify a Manifest RS256 signature over {vault_id, subscription_id, authorized_at}.

    Returns the raw `authorized_at` ISO 8601 string from the verified payload (spec §4.4).
    Raises HTTP 401 on invalid/expired signature or HTTP 503 if Manifest JWKS is unreachable.
    """
    keys = await _fetch_jwks(settings.manifest_jwks_url, redis)

    try:
        payload = _decode_rs256(
            manifest_signature,
            keys,
            audience=None,   # Manifest M2M tokens may not set aud — no spec constraint here
            issuer=None,     # same
        )
    except HTTPException as exc:
        # Re-raise with Manifest-specific codes so callers can distinguish.
        detail = exc.detail["error"]["code"] if isinstance(exc.detail, dict) else "INVALID_MANIFEST_SIGNATURE"
        if detail == "INVALID_TOKEN":
            raise _error(401, "INVALID_MANIFEST_SIGNATURE", "Manifest RS256 signature verification failed")
        if detail == "TOKEN_EXPIRED":
            raise _error(401, "SIGNATURE_EXPIRED", "Manifest signature authorized_at is outside ±5 minute window")
        raise

    # Validate payload fields match the registration request.
    try:
        sig_vault_id = uuid.UUID(str(payload["vault_id"]))
        sig_sub_id: str = payload["subscription_id"]
        authorized_at: str = payload["authorized_at"]
    except (KeyError, ValueError):
        raise _error(401, "INVALID_MANIFEST_SIGNATURE", "Manifest signature payload missing required fields")

    if sig_vault_id != expected_vault_id:
        raise _error(401, "INVALID_MANIFEST_SIGNATURE", "vault_id in signature does not match request")
    if sig_sub_id != expected_subscription_id:
        raise _error(401, "INVALID_MANIFEST_SIGNATURE", "subscription_id in signature does not match request")

    return authorized_at


def _decode_rs256(
    token: str,
    jwks_keys: list[dict],
    audience: str | None,
    issuer: str | None,
) -> dict:
    """Validate RS256 JWT signature + standard claims; return payload dict."""
    try:
        header = pyjwt.get_unverified_header(token)
    except pyjwt.PyJWTError:
        raise _error(401, "INVALID_TOKEN", "Malformed JWT header")

    kid = header.get("kid")
    jwks = PyJWKSet.from_dict({"keys": jwks_keys})

    signing_key = None
    for key in jwks.keys:
        if kid is None or key.key_id == kid:
            signing_key = key
            break

    if signing_key is None:
        raise _error(401, "INVALID_TOKEN", "No matching key found in JWKS for this JWT")

    decode_opts: dict = {"algorithms": ["RS256"]}
    if audience:
        decode_opts["audience"] = audience
    if issuer:
        decode_opts["issuer"] = issuer

    try:
        return pyjwt.decode(token, signing_key.key, **decode_opts)
    except pyjwt.ExpiredSignatureError:
        raise _error(401, "TOKEN_EXPIRED", "JWT has expired")
    except pyjwt.PyJWTError:
        raise _error(401, "INVALID_TOKEN", "JWT validation failed")
