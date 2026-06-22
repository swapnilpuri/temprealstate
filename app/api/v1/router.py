"""Aggregates per-resource routers. See spec §18.2 for the full endpoint table.

Add one `include_router` call per resource as each Build Order phase (spec §20) lands:
  Phase A: vaults, subscriptions
  Phase B: artifacts (ingress), aliases
  Phase C: quarantine, parse-requests
  Phase D: partitions, access-groups, access-group-templates, named-grants
  Phase E: egress (artifacts download/share/copy), trusted-senders (deferred from B/D —
           needed now to close the TRUSTED_SENDER_REMOVED audit gap), audit-log, platform

NOTE: `platform.router` (GET /vaults/metrics) MUST be included before `vaults.router`
(GET /vaults/{vault_id}) — same path-shape collision as the access-groups sync-template route;
Starlette matches by registration order, not by which segment happens to parse as a UUID.
"""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    access_groups,
    aliases,
    artifacts,
    egress,
    named_grants,
    parse_requests,
    partitions,
    platform,
    quarantine,
    subscriptions,
    templates,
    trusted_senders,
    vaults,
)

api_router = APIRouter(prefix="/v1")

api_router.include_router(platform.router)
api_router.include_router(vaults.router)
api_router.include_router(subscriptions.router)
api_router.include_router(artifacts.router)
api_router.include_router(aliases.router)
api_router.include_router(quarantine.router)
api_router.include_router(parse_requests.router)
api_router.include_router(partitions.router)
api_router.include_router(access_groups.router)
api_router.include_router(templates.router)
api_router.include_router(named_grants.router)
api_router.include_router(egress.router)
api_router.include_router(trusted_senders.router)
