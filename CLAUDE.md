# VaultCore — Claude Code Project Instructions

VaultCore is a domain-blind, secure artifact vault engine (Layer 1A of OneEstateOS). It is part of the
Technology Core Bundle (GateKeeper + VaultCore + Parse Engine), sold as licensed infrastructure.

**Authoritative spec:** [docs/spec/VaultCore_Infrastructure_Spec_Baseline_v1_0.md](docs/spec/VaultCore_Infrastructure_Spec_Baseline_v1_0.md)
This document supersedes all prior VaultCore versions. If something you need is not covered there, **stop
and update the spec first** (see "Spec Drift" below) — do not improvise undocumented behavior.

Open questions / pre-launch gates: [docs/OPEN_QUESTIONS.md](docs/OPEN_QUESTIONS.md)
Spec drift log: [docs/SPEC_DRIFT_LOG.md](docs/SPEC_DRIFT_LOG.md)

## What VaultCore is NOT

No real estate concepts, no deal stages, no portfolio constructs, no manifestation types, no billing
rules, no subscription tier logic. If you find yourself writing an `if` branch on what an anchor_id or
subscription_id *means*, stop — that's a Layer 3 / Manifest concern and does not belong here.

## Non-negotiable principles (reject any code that violates these on sight)

1. **Domain Blindness** — zero domain-specific logic. VaultCore serves opaque anchor IDs, subscription
   IDs, and context tokens; it never interprets them.
2. **Slug Immutability** — `email_slug` / `url_slug` are assigned once at creation, never changed. PATCH on
   a slug field is a defect, not a feature request.
3. **Parse Engine Never Called Directly** — only triggered via VaultCore events (`ArtifactReceived`,
   `ArtifactApprovedFromQuarantine`, `ParseRequested`).
4. **Synchronous Blocking Ingress Gate** — the security gate runs synchronously on every artifact, every
   channel. Nothing is written to storage if it rejects. No deferred/async enforcement path, ever.
5. **Append-Only Audit Trail** — audit rows are never updated or deleted, survive `SEALED` permanently.
   Only pseudonymous `audit_actor_id`s — never a real `user_id`.
6. **Parse Engine Never Stores Results** — transit S3 (30-day TTL) + DynamoDB job state (90-day TTL)
   only. Permanent persistence is the consumer app's job.
7. **`platform:read` Is Management Portal Only** — never issue this scope to a consumer app credential.
8. **`SUPER_ADMIN` Is a Customer Role** — `vault:superadmin` belongs to the vault creator (a customer).
   One Estate staff / Management Portal never hold it.
9. **Complete Layer Independence (Directional)** — VaultCore never calls upward into Layer 3. The only
   exception: fetching Manifest's JWKS public key for RS256 signature verification (not a runtime API
   call).
10. **Spec Drift Is the Primary Risk** — any implementation decision not covered in the spec must update
    the spec doc first, then be implemented. Log it in `docs/SPEC_DRIFT_LOG.md` either way.
11. **REST vs Event Bus** — synchronous response needed → REST. Fire-and-forget state change → Event
    Bus. Never both for the same operation.
12. **Manifest Is the Sole Layer 3 Event Bus Gateway** — no consumer app gets direct Event Bus producer
    credentials.

Other absolutes worth keeping in working memory while coding:
- `POST /v1/vaults/{id}/unseal` does not exist and never will. Seal reversal is an engineering runbook
  (OQ-4), never an API call.
- VaultCore **never** deletes vault data or artifacts in response to subscription status changes
  (`INACTIVE`/`REVOKED` are access states, not data states).
- GateKeeper JWKS unreachable → HTTP 503. **No cached-key fallback, no fail-open.** This is intentional.
- `NONE` access level → HTTP 404, never 403. Never reveal artifact existence to a no-access role.
- Quarantine zone is a separate S3 prefix/IAM policy from the safe zone. The main VaultCore role cannot
  read quarantine. Parse is never triggered on quarantined artifacts.
- Hard artifact size ceiling: 2 GB, enforced synchronously at ingress. Non-negotiable.

## Architecture quick reference

- **Database:** shared RDS instance `oneestateos-core-db` (NOT a dedicated instance). VaultCore owns
  database `vaultcore_db`, schema `vc`. Schema created by Alembic migrations on first deploy, not
  pre-created manually. Never add cross-database foreign keys.
- **Auth:** GateKeeper-issued RS256 JWTs, validated via JWKS (`GATEKEEPER_JWKS_URL`, 15-min Redis cache).
  Three-gate model per request: (1) JWT validity + scope + trusted-app check, (2) `subscription_id`
  authorized on this vault (skipped only for `POST /v1/vaults`), (3) role → access group → access level.
- **Storage:** S3, two zones per vault (`quarantine`, `safe`), key format
  `{vault_id}/{zone}/{artifact_id}/{original_filename}`.
- **Event Bus:** Redis Streams now (`oneestateos-cache`), migrating to Kafka/MSK at ~500K events/day,
  non-breaking. VaultCore is publisher-only — never subscribes. Envelope schema owned by the Event Bus
  Infrastructure Spec, not redefined here.
- **Cross-service trust:** GateKeeper JWKS for all consumer/API JWTs. Manifest JWKS
  (`MANIFEST_JWKS_URL`) only for verifying RS256 signatures on subscription-registration calls from
  Manifest (machine-to-machine, no user JWT involved).

## Build order (Workstream A) — implement in this sequence

See spec §20 for full deliverable lists. Treat phase gates as hard blockers for dependent workstreams,
not for you — but don't skip ahead and build phase D before phase A's tables/events exist.

| Phase | Focus | Hard gate produced |
|---|---|---|
| A | Vault identity, subscriptions, slug generation, OPERATIONAL/SEALED state machine | Event Bus envelope schema v1 published — blocks Parse Engine |
| B | Six ingress channels, synchronous security gate, ingress alias registry, SMTP routing, VSUT validation | — |
| C | Quarantine zone dispositions, SES integration, parse request handling | — |
| D | Storage telemetry, partitions, access control + templates, named user grants, tag filtering | Vault identity/ingress/access/audit stable — blocks Consumer Apps |
| E | Egress, full audit trail (34 event types), `platform:read`, idempotency, rate limiting, OpenAPI, load testing | — |

Use `/vc-implement-phase` to pick up the next phase in order with the right checklist.

## Working agreements

- Every table, enum, and endpoint in the spec is a contract — match field names, types, and nullability
  exactly. Don't rename for "cleaner" code.
- Every state transition that the spec says is audit-logged or event-published must actually emit that
  audit row / event in the same code path, not as a follow-up TODO.
- Before adding any business rule, ask: "does this belong in VaultCore, or in the consumer app / Layer 2
  config?" Default answer is the latter.
- Run `/vc-spec-check` against the diff before considering a phase done.
