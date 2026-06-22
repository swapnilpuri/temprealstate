---
name: vc-implement-phase
description: Implement the next sequential phase (A through E) of the VaultCore Build Order from the Infrastructure Spec, with the correct tables, API endpoints, events, and audit wiring for that phase. Use when picking up VaultCore implementation work, optionally with an explicit phase letter argument.
---

# VaultCore — Implement Next Phase

Build VaultCore strictly in the order defined by spec §20 (Implementation Build Order). Read
`docs/spec/VaultCore_Infrastructure_Spec_Baseline_v1_0.md` §20 and `CLAUDE.md`'s build-order table
before doing anything else.

## Determine the target phase

- If the user passed a phase letter (A–E) as an argument, use it.
- Otherwise, inspect `app/` and `alembic/versions/` to figure out which phase's deliverables already
  exist (check for `vc.vault`, `vc.artifact`, `vc.quarantine_event`, `vc.vault_partition`,
  `vc.egress_event` as phase markers for A/B/C/D/E respectively) and pick up the next incomplete one.
- State which phase you're implementing and why, in one sentence, before starting.

## Phase deliverable checklists (spec §20)

**Phase A — Vault identity (weeks 1–2).**
`vc.vault` (with `owner_user_id`), `vc.vault_status_history`, `vc.vault_subscriptions`. Vault creation
API (§3.3 transaction steps, including `UNIQUE(owner_user_id, anchor_id)` → HTTP 200 `VAULT_EXISTS`
short-circuit). Gate 2 subscription validation wired into the JWT flow. Slug generation (§3.2 — RFC
5321 64-char ceiling, `-2`/`-3` suffixing, truncate base to 61 chars). OPERATIONAL/SEALED state machine
(§3.4 — no unseal endpoint, ever). Subscription management API: POST/PATCH (Manifest-only, RS256
signature per §4.4) + GET. `VaultCreated` and `SubscriptionAuthorized` events.
**Hard gate to close this phase:** Event Bus envelope schema v1 published to GitHub.

**Phase B — Ingress + S3 (weeks 3–4).**
All six ingress channels (§6.1). Synchronous blocking security gate (§6.2 — ClamAV, magic-byte MIME
check, SHA-256, 2GB ceiling, OPERATIONAL check). `vc.ingress_alias` + alias API. SMTP routing
resolution algorithm exactly as ordered in §5.3 (alias ACTIVE → alias INACTIVE → base slug → catchall
→ reject). VSUT validation (§6.4, all 7 steps, JWKS + Redis revocation). `vc.artifact` with
`quarantine_reason`. S3 quarantine/safe prefixes with separate IAM policies. `vc.trusted_sender_whitelist`.
`ArtifactReceived` / `ArtifactQuarantined` events.

**Phase C — Quarantine (weeks 5–6).**
All five disposition actions (§8.1: APPROVE, REJECT, TRUST SENDER, ASSIGN CONTEXT, RE-QUARANTINE) with
correct scopes (`vault:admin` except ASSIGN CONTEXT which is `vault:superadmin`). `vc.quarantine_event`
(append-only). The three quarantine-disposition events. AWS SES ingress integration. `vc.parse_request`
+ `ParseRequested` event (§15).

**Phase D — Storage/partitions/access control (weeks 7–8).**
`vc.artifact_storage_event` (append-only, transactional with artifact writes). `vc.vault_partition` +
CRUD (root partition non-deletable, deletion guard on non-empty partitions). `vc.access_group` +
`vc.access_group_membership`. All three template tables (§10.4) + template API including clone +
two-tier PLATFORM/CONSUMER isolation (§10.5). Effective group resolution algorithm (§10.2) materialised
+ Redis-cached, invalidated on `ACCESS_GROUP_MODIFIED`/`NAMED_GRANT_REVOKED`. `vc.named_user_grant`
(max 90-day expiry enforced). Tag-based filtering with AND logic, single-vault scope.
**Hard gate to close this phase:** vault identity + ingress + access control + audit trail stable.

**Phase E — Egress/audit/platform/hardening (weeks 9–12).**
Pre-signed URL egress (15-min TTL), batch download, email share, cross-vault copy. `vc.egress_event`
written **before** the egress operation executes (write-before-execute, not after). All 34 audit event
types from §14.2 wired to their actual trigger points — cross-check the catalogue table line by line.
`vc.vault_audit_log`. Audit query + full vault export. `platform:read` endpoints (3 of them, Management
Portal only). Idempotency-Key handling (24h dedupe). Rate limiting. OpenAPI docs. Load testing.

## Workflow

1. State the phase and read the relevant spec section(s) referenced above in full before writing code.
2. Write the Alembic migration for any new tables/enums first. Match field names, types, nullability,
   and ON DELETE behavior exactly to the spec tables — don't improvise convenience columns.
3. Implement the service/business logic, then the API route, then event publication, then audit
   logging — in that order, in the same change.
4. Write tests that specifically assert the things the spec calls out as non-negotiable (slug
   immutability rejection, Gate 2 enforcement, NONE→404 not 403, append-only enforcement, etc.), not
   just happy-path CRUD.
5. Run `/vc-spec-check` against the diff before declaring the phase increment done.
6. If you hit a decision the spec doesn't cover, stop and add it to `docs/SPEC_DRIFT_LOG.md` (and
   amend the spec doc itself if it's a real gap) before writing code that depends on it.

Do not start Phase B work while Phase A's vault-creation transaction or Gate 2 enforcement is
incomplete, and do not start Phase D's access-control work before Phase B's artifact table exists —
later phases assume earlier tables and events are already in place.
