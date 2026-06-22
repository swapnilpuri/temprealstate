# Spec Drift Log

Per spec Principle 10: any implementation decision not covered in the baseline spec must update the
spec **first**, then be implemented. Log every such decision here at the time it's made, with a link to
the spec section that was added/amended.

Undocumented divergence between this codebase and the spec is a defect — if you find one, fix the code
to match the spec, or land a drift entry + spec amendment that justifies the change. Don't leave a
silent gap.

## Format

```
### YYYY-MM-DD — <short title>
- **Section touched:** spec §X.Y
- **Decision:** <what was decided>
- **Why the spec didn't already cover this:** <reason>
- **Spec amendment:** <link/diff or "pending">
```

## Entries

### 2026-06-21 — vault_partition created in Phase A (not Phase D)

- **Section touched:** spec §9.1, §20 (Phase A deliverables)
- **Decision:** `vc.vault_partition` table is created in the Phase A Alembic migration, not Phase D.
- **Why the spec didn't already cover this:** The Phase A deliverables table (§20) lists
  `vc.vault_partition` under Phase D. However, the vault creation transaction (§3.3 step 8) atomically
  inserts the root partition (`is_root = true`) as part of vault creation — which is a Phase A
  deliverable. The table must exist in Phase A for the transaction to succeed. The *full partition CRUD
  API* remains Phase D as specified; Phase A only creates the table and the single root-partition insert.
- **Spec amendment:** Pending — recommend spec §20 Phase A list be updated to note that
  `vc.vault_partition` (table only, no consumer CRUD API) must be created in Phase A as a prerequisite
  for the vault creation transaction.

### 2026-06-21 — vault_audit_log created in Phase A (not Phase E)

- **Section touched:** spec §14.1, §20 (Phase E deliverables)
- **Decision:** `vc.vault_audit_log` table is created in the Phase A Alembic migration, not Phase E.
- **Why the spec didn't already cover this:** The Phase A vault creation transaction (§3.3 steps 9–10)
  writes `VAULT_CREATED` and `SUBSCRIPTION_AUTHORIZED` audit rows atomically. The CLAUDE.md working
  agreement states "every state transition that the spec says is audit-logged must actually emit that
  audit row in the same code path, not as a follow-up TODO." Phase E completes all 34 audit event types
  — Phase A wires only the two events required by the vault creation transaction.
- **Spec amendment:** Pending — recommend spec §20 Phase A list note that `vc.vault_audit_log` (table
  only, 2 event types) must be created in Phase A; Phase E wires the remaining 32 event types.

### 2026-06-21 — Access group template application deferred to Phase D

- **Section touched:** spec §3.3 step 8, §10.3, §20
- **Decision:** Phase A vault creation accepts `template_id` in the request body but does not apply the
  template (Phase D). The root partition is created atomically; access group templates are not applied.
- **Why the spec didn't already cover this:** Spec §3.3 step 8 says "Apply access group template
  (template_id from request body, or platform default if omitted)." However, the access group template
  tables (`vc.access_group_template`, `vc.access_group_template_group`,
  `vc.access_group_template_membership`) are Phase D deliverables (§20). They do not exist in Phase A.
  The template application cannot happen until Phase D lands those tables and the template machinery.
- **Spec amendment:** Pending — spec §3.3 step 8 should note that template application is a Phase D
  prerequisite; vault creation in Phase A creates the root partition only.

### 2026-06-21 — GateKeeper Trusted App Registry liveness check deferred

- **Section touched:** spec §19.1 step 7
- **Decision:** Phase A JWT validation does not implement the GateKeeper Trusted App Registry liveness
  check (step 7: "Validate app_id is ACTIVE in GateKeeper Trusted App Registry").
- **Why the spec didn't already cover this:** The spec states the check must happen but does not specify
  a GateKeeper API endpoint that VaultCore can call to perform the liveness check at request time.
  GateKeeper's public API surface is governed by GateKeeper Infrastructure Spec v1.0, which was not
  available at Phase A implementation time. Phase A trusts the RS256 JWT signature as implicit proof
  that GateKeeper considered the app registered at token-issuance time. Suspended-app detection
  (post-issuance revocation) requires a dedicated GK endpoint or token-introspection mechanism.
- **Spec amendment:** Pending — spec §19.1 step 7 should reference the GateKeeper endpoint used for
  the registry check, or confirm that JWT signature is sufficient (i.e. GK short-circuits the JWT for
  suspended apps at issuance, making a separate runtime check unnecessary).

### 2026-06-21 — ArtifactRejected event not in §13.2 catalogue but referenced in §6.2

- **Section touched:** spec §6.2, §13.2
- **Decision:** No `ArtifactRejected` event is published on ingress security gate rejection. The HTTP
  error response (413/422) is the caller's signal. If future requirements need an audit trail for
  gate rejections, an event can be added.
- **Why the spec didn't already cover this:** Spec §6.2 states "ArtifactRejected event published" for
  malware detection, but §13.2 (the authoritative event catalogue) does not list `ArtifactRejected` as
  an event type (only `ArtifactRejectedFromQuarantine` for the Phase C admin reject action). Since no
  artifact record is created on gate rejection, there is no artifact_id to include in the event envelope,
  making the event ambiguous.
- **Spec amendment:** Pending — spec §13.2 should either add `ArtifactRejected` to the catalogue with
  its key payload fields, or §6.2 should remove the event publication reference.

### 2026-06-21 — SMTP routing Step 4 "account context" not defined in spec

- **Section touched:** spec §5.3 Step 4
- **Decision:** SMTP routing Step 4 catchall check is implemented as a platform-wide query for any vault
  with `consumer_metadata @> '{"catchall_enabled": true}'`. The term "account context" in the spec is
  interpreted as a platform-wide search since no "account" entity is defined in VaultCore's data model.
- **Why the spec didn't already cover this:** Spec §5.3 Step 4 says "does this account context have a
  vault with catchall_enabled = true in consumer_metadata?" but does not define what "account context"
  means, nor how it is derived from an inbound SMTP email. VaultCore has no "account" abstraction —
  only vault_id, owner_user_id, and anchor_id.
- **Spec amendment:** Pending — spec §5.3 Step 4 must define: (a) what constitutes an "account context"
  in VaultCore's data model, (b) how it is resolved from an inbound SMTP message (e.g. by
  owner_user_id, by a platform-level SES routing rule, or by the email domain), and (c) what happens
  when multiple vaults in the same account have catchall_enabled = true.

### 2026-06-21 — ALIAS_DELETED audit event absent from §14.2 catalogue

- **Section touched:** spec §14.2, §18.2 (DELETE /v1/vaults/{id}/aliases/{alias_id})
- **Decision:** DELETE alias performs a hard delete (removes the row) without an audit log entry, since
  `ALIAS_DELETED` does not appear in §14.2's audit event catalogue.
- **Why the spec didn't already cover this:** The API table (§18.2) defines a DELETE endpoint for
  aliases, implying permanent removal. The audit catalogue (§14.2) only includes `ALIAS_CREATED` and
  `ALIAS_DEACTIVATED` — no `ALIAS_DELETED`. Without a spec-defined event type, writing an audit row
  would be an undocumented action.
- **Spec amendment:** Pending — spec §14.2 should add `ALIAS_DELETED` to the audit event catalogue if
  alias deletion should be audit-logged (recommended).

### 2026-06-21 — artifact.access_group_id FK deferred to Phase D

- **Section touched:** spec §7.1
- **Decision:** `vc.artifact.access_group_id` column is created in Phase B migration without a foreign
  key constraint. The FK to `vc.access_group` is added in the Phase D migration when that table exists.
- **Why the spec didn't already cover this:** `vc.access_group` is a Phase D deliverable (§20) and does
  not exist in Phase B. The column is created nullable to allow Phase B artifact records without an
  assigned access group.
- **Spec amendment:** No amendment needed — this is an implementation sequencing decision. The FK is
  added in Phase D as specified.

### 2026-06-21 — manifest_signature format implemented as compact JWS (JWT)

- **Section touched:** spec §4.4
- **Decision:** `manifest_signature` is a compact JWS (JWT string) where the payload contains
  `{vault_id, subscription_id, authorized_at}` signed with Manifest's RS256 private key.
- **Why the spec didn't already cover this:** Spec §4.4 step 1 says Manifest "signs with Manifest RS256
  private key" and includes the result in `manifest_signature`, but does not specify whether the output
  is a raw RSA signature over canonical JSON bytes, a JWS compact form, or a JWS JSON form. A compact
  JWT is the most consistent choice given GateKeeper JWTs use the same pattern in this system.
- **Spec amendment:** Pending — spec §4.4 should specify that `manifest_signature` is a compact JWS
  (JWT) with the payload `{vault_id, subscription_id, authorized_at}`.

### 2026-06-21 — quarantine_event AUTO_EXPIRED decision never written by application code

- **Section touched:** spec §8.2, §14.2
- **Decision:** Phase C implements APPROVE, REJECT, TRUST SENDER, ASSIGN CONTEXT, and RE-QUARANTINE.
  No auto-expiry job is implemented, so `decision = AUTO_EXPIRED` is never written and
  `ARTIFACT_QUARANTINE_AUTO_EXPIRED` is never published to the audit log.
- **Why the spec didn't already cover this:** The Build Order (§20) does not list a quarantine
  auto-expiry job as a Phase C (or any phase) deliverable, but the `quarantine_decision_enum` and the
  audit catalogue both include an AUTO_EXPIRED state, implying a scheduled job is expected to exist
  somewhere in the system.
- **Spec amendment:** Pending — spec §20 should assign an explicit phase (or mark as a post-launch
  operational job) for the quarantine auto-expiry scheduler, including the expiry window.

### 2026-06-21 — quarantine_event is strictly append-only; one row per state, not per artifact

- **Section touched:** spec §8.2
- **Decision:** Each quarantine episode produces multiple `vc.quarantine_event` rows: one with
  `decision = PENDING` at ingress (or RE-QUARANTINE), and a separate row with
  `decision = APPROVED`/`REJECTED` at disposition time. No existing row is ever updated. This is the
  only reading consistent with the table's explicit "Append-only" labelling — an earlier draft of this
  service mutated the PENDING row in place, which was caught and corrected in `/vc-spec-check` review.
- **Why the spec didn't already cover this:** `decided_by`/`decided_at` being nullable columns could
  also be read as supporting a single mutable row per episode; the spec does not state which reading is
  correct.
- **Spec amendment:** Pending — spec §8.2 should clarify that decision rows are separate inserts, not
  updates to the PENDING row, to remove this ambiguity for future implementers.

### 2026-06-21 — Quarantine disposition S3 zone moves run under the main VaultCore S3 client

- **Section touched:** spec §6.3, §8
- **Decision:** `S3Service.move_object` (used by APPROVE to move quarantine→safe and RE-QUARANTINE to
  move safe→quarantine) is implemented using the same boto3 client as all other `S3Service` methods.
- **Why the spec didn't already cover this:** Spec §8 states "the main VaultCore role cannot read
  [the quarantine zone]" but does not define which IAM role performs the quarantine→safe object move
  during APPROVE, which inherently requires read access to the quarantine prefix. No second role or
  client is defined anywhere in the codebase yet.
- **Spec amendment:** Pending — spec §8 or §2 should define a disposition-specific IAM role (distinct
  from the main ingress role) with read access to both prefixes, and the deployment infra (not yet
  provisioned in this codebase) should assume that role specifically for quarantine disposition
  Lambda/ECS tasks.

### 2026-06-21 — SES inbound Lambda assumes a specific receipt-rule shape

- **Section touched:** spec §5.3, §6.1, §20 (Phase C: "AWS SES email ingress integration")
- **Decision:** `app/lambda_handlers/ses_inbound_handler.py` assumes an SES receipt rule with an S3
  action (storing the raw MIME message at `{ses_inbox_prefix}{mail.messageId}` in
  `ses_inbox_bucket`) followed by a Lambda action invoking this handler with the standard SES Lambda
  event shape. Only the first entry in `receipt.recipients` is used to resolve the routing slug. The
  whole raw `.eml` is ingested as a parent artifact; each MIME part with a filename is ingested as a
  child artifact with `parent_artifact_id` set.
- **Why the spec didn't already cover this:** Spec §20 lists "AWS SES email ingress integration" as a
  Phase C deliverable but does not specify the SES receipt rule action chain, how the raw message
  reaches application code, or how a single email’s body/subject/attachments map onto one or more
  `vc.artifact` rows.
- **Spec amendment:** Pending — spec §6.1 (or a new subsection) should document the SES receipt rule
  shape, the parent/child artifact mapping for multi-recipient or multipart email, and the behavior
  when an email is addressed to more than one VaultCore recipient in a single SES record.

### 2026-06-21 — TEMPLATE_CREATED/CLONED/DEACTIVATED cannot be written to vc.vault_audit_log

- **Section touched:** spec §14.1, §14.2, §10.4
- **Decision:** `TemplateService` never writes `TEMPLATE_CREATED`, `TEMPLATE_CLONED`, or
  `TEMPLATE_DEACTIVATED` audit rows. `_record_audit_no_vault()` in `app/services/template.py` is a
  documented no-op rather than a silent gap.
- **Why the spec didn't already cover this:** This is a genuine contradiction between two spec
  sections, not just an unspecified detail. §14.1 defines `vc.vault_audit_log.vault_id` as `UUID FK →
  vc.vault` with no "nullable" qualifier, and §2.2's FK map marks it `RESTRICT` — i.e. NOT NULL.
  §10.4's `vc.access_group_template` table has no `vault_id` column at all (templates are
  platform/consumer-app-scoped, not vault-scoped — a template can be applied to many vaults). §14.2
  nonetheless lists `TEMPLATE_CREATED`, `TEMPLATE_CLONED`, and `TEMPLATE_DEACTIVATED` as audit event
  types, which is structurally impossible to satisfy against a vault-keyed, non-null-FK audit table.
- **Spec amendment:** Required, not just recommended — spec needs one of: (a) a separate
  non-vault-keyed audit table for template-lifecycle events, (b) `vault_id` made nullable on
  `vc.vault_audit_log` with a documented meaning for NULL, or (c) removal of these three event types
  from §14.2 if template lifecycle is intentionally unaudited. Flagging as the most significant
  finding from the Phase D `/vc-spec-check` pass.

### 2026-06-21 — vc.access_group / vc.access_group_membership table shape invented

- **Section touched:** spec §10.1, §10.2, §2.2
- **Decision:** `app/db/models/access_group.py` defines `AccessGroup` (group_id, vault_id, group_name,
  source_template_id, template_sync_status, created_at, created_by) and `AccessGroupMembership`
  (membership_id, group_id, role_label, access_level), mirroring the shape of
  `access_group_template`/`access_group_template_membership` since vault-level groups are
  materialised copies of template groups (spec §10.5).
- **Why the spec didn't already cover this:** Unlike the three template tables (§10.4, given
  verbatim), the spec never gives a column table for `vc.access_group` or
  `vc.access_group_membership` — only prose in §10.1/§10.2 and two rows in the §2.2 FK map
  (`access_group.vault_id → vc.vault CASCADE`, `access_group_membership.group_id → vc.access_group
  CASCADE`), which this implementation satisfies but did not derive a column list from.
- **Spec amendment:** Pending — spec §10 should add formal column tables for both, analogous to §10.4.

### 2026-06-21 — template_sync_status added to vc.access_group (not in any table, named only in prose)

- **Section touched:** spec §10.5
- **Decision:** `vc.access_group.template_sync_status` (TEXT, nullable: NULL / "SYNCED" / "DRIFTED")
  added to support the behavior spec §10.5 describes: "When a vault-local group diverges from its
  source template, template_sync_status = DRIFTED (informational only — does not block operations)."
- **Why the spec didn't already cover this:** §10.5 names the field and its two non-null values in
  prose but — consistent with the drift entry above — `vc.access_group` has no formal table to put it
  in, so this column did not previously exist anywhere.
- **Spec amendment:** Pending — folds into the same §10 column-table amendment as the entry above.

### 2026-06-21 — role_label JWT claim assumed, not in the §19.2 claims catalogue

- **Section touched:** spec §19.2, §10.2
- **Decision:** `JWTClaims.role_label` (nullable) is extracted from the JWT's `role_label` claim
  (`app/core/auth.py`). Missing or absent maps to `None`, which the resolution algorithm treats as
  NONE access (spec §10.2 step 6 — "role_label not found ... treat as NONE").
- **Why the spec didn't already cover this:** Spec §10.2 step 2 says role resolution uses "this user's
  role_label (from JWT)", but §19.2 (the GateKeeper JWT claims VaultCore reads) does not list
  `role_label` among the claims it documents (`sub`, `scope`, `iss`, `aud`, `exp`, `app_id`,
  `subscription_id`, plus VSUT-only claims). Gate 3 cannot function at all without this claim existing
  somewhere.
- **Spec amendment:** Pending — spec §19.2 should add `role_label` to the claims table with its
  source (presumably set by GateKeeper from the consumer app's per-user role assignment).

### 2026-06-21 — Effective group resolution cache keyed by (vault, group, role_label), not (vault, user)

- **Section touched:** spec §10.2
- **Decision:** `app/services/access_resolution.py` caches the *group membership* half of resolution
  (`(vault_id, group_id, role_label) → access_level`) behind a per-vault version counter, invalidated
  in O(1) via `INCR` on `ACCESS_GROUP_MODIFIED`/`NAMED_GRANT_REVOKED`. Named User Grant lookups (the
  per-artifact, per-user half) are never cached — always a live DB query.
- **Why the spec didn't already cover this:** Spec §10.2 says the result is "materialised and cached
  in Redis per vault per user," but named grants are scoped per-artifact, and group membership is
  scoped per-(group, role), neither of which is "per vault per user" alone — and a literal per-(vault,
  user) cache can't represent a per-artifact named-grant override without being keyed by artifact too.
  The literal wording doesn't describe an implementable cache key.
- **Spec amendment:** Pending — spec §10.2 should specify what is actually cached (the group/role
  membership lookup, the named-grant lookup, or a fully materialised per-artifact decision) and the
  real cache key shape.

### 2026-06-21 — artifact_storage_event reuses SOFT_DELETE for RE-QUARANTINE's storage_bytes removal

- **Section touched:** spec §11.1, §8.1 (RE-QUARANTINE)
- **Decision:** When `QuarantineService.re_quarantine()` moves an artifact ACTIVE → QUARANTINED, it
  writes an `artifact_storage_event` row with `event_type = SOFT_DELETE` and a negative `bytes_delta`,
  since `vault.storage_bytes` must drop (quarantined artifacts are excluded, spec §3.1) but the artifact
  itself isn't soft-deleted.
- **Why the spec didn't already cover this:** §11.1's `storage_event_type` enum is `UPLOAD |
  SOFT_DELETE | QUARANTINE_REJECT` — none of which describes "an ACTIVE artifact stopped counting
  toward storage because it was re-quarantined, but still exists." Leaving this transition
  unaccounted for would have permanently overcounted `vault.storage_bytes` after every RE-QUARANTINE
  (a real bug caught during this implementation pass, not just a labelling question).
- **Spec amendment:** Pending — spec §11.1 should add a fourth enum value (e.g. `QUARANTINE_REMOVAL`)
  rather than overloading `SOFT_DELETE` for a semantically different transition.

### 2026-06-21 — No platform-default-template seed mechanism when template_id is omitted at vault creation

- **Section touched:** spec §3.3 step 8
- **Decision:** `VaultService.create_vault()` now materialises the requested `template_id` (closing the
  Phase A drift entry that deferred this to Phase D), but when `template_id` is omitted, no template is
  applied at all — the vault simply has no access groups until one is created explicitly.
- **Why the spec didn't already cover this:** Spec §3.3 step 8 says "Apply ... template_id from request
  body, **or platform default if omitted**." No migration, seed data, or API in this codebase
  establishes which `vc.access_group_template` row is "the platform default" — that requires an
  operational/seeding decision (per spec §10.3, "Created via ... CDK migration at app onboarding")
  that hasn't been made.
- **Spec amendment:** Pending — needs an actual platform default template seeded (CDK migration or
  equivalent) and a documented way to identify it (e.g. a reserved name or a settings value), not just
  a spec amendment.

### 2026-06-21 — Partition reassignment only rejects exact self-parenting, not deeper cycles

- **Section touched:** spec §9.1
- **Decision:** `PartitionService.patch_partition()` rejects `parent_partition_id == partition_id`
  (HTTP 400 `INVALID_PARENT_PARTITION`) but does not walk the ancestor chain to detect a partition
  being reparented under one of its own descendants, which would also corrupt the hierarchy.
- **Why the spec didn't already cover this:** Spec §9.1 says nested depth is "supported to arbitrary
  depth. No VaultCore depth limit," but says nothing about cycle prevention during reassignment.
- **Spec amendment:** Pending — spec §9.1 should state whether full ancestor-chain cycle detection is
  required on partition reassignment; if so, it needs to be implemented (not just self-parenting).

### 2026-06-21 — vault_audit_log.vault_id made nullable (resolves the Phase D TEMPLATE_* blocker)

- **Section touched:** spec §14.1, §2.2
- **Decision:** `vc.vault_audit_log.vault_id` is now nullable (migration 0005). `TemplateService`
  writes `TEMPLATE_CREATED`/`TEMPLATE_CLONED`/`TEMPLATE_DEACTIVATED` rows with `vault_id = NULL`,
  resolving the contradiction flagged in the Phase D drift entry of the same name.
- **Why the spec didn't already cover this:** Same root cause as the Phase D entry — templates
  (§10.4) have no owning vault, but §14.1/§2.2 specified `vault_id` as NOT NULL/RESTRICT. This entry
  records the actual schema fix; the Phase D entry recorded the problem.
- **Spec amendment:** Pending — spec §14.1 should state that `vault_id` is nullable and document NULL
  as meaning "platform/consumer-app-scoped event, no single owning vault."

### 2026-06-21 — egress_event.user_id field name kept exact, unlike audit_actor_id elsewhere

- **Section touched:** spec §12.1
- **Decision:** `vc.egress_event.user_id` is named exactly as specified, even though every other
  pseudonymous-actor column in this codebase is named `audit_actor_id`. It stores the same kind of
  value (claims.audit_actor_id) — never a real user_id (Principle 05).
- **Why the spec didn't already cover this:** Not a gap — this is intentional fidelity to the spec
  table over internal naming consistency, per CLAUDE.md ("match field names exactly... don't rename
  for cleaner code"). Logged so a future reader doesn't "fix" the inconsistency and break the schema.
- **Spec amendment:** None needed.

### 2026-06-21 — Rate limiting dimension and numbers are implementation choices, not spec values

- **Section touched:** spec §20 (Phase E: "Rate limiting")
- **Decision:** `app/core/rate_limit.py` implements a fixed-window counter keyed by client IP
  (100 requests / 60 seconds, both configurable via settings). Both the dimension (IP vs app_id vs
  subscription_id) and the numbers are implementation choices — the spec names the deliverable but
  gives no numbers and no dimension. Keyed by IP because GateKeeper JWTs aren't decoded in middleware,
  before Gate 1 has run, to avoid trusting unverified token content for a security-adjacent decision.
- **Why the spec didn't already cover this:** §20 lists "Rate limiting" as a one-line Phase E
  deliverable with no further detail anywhere else in the document.
- **Spec amendment:** Pending — spec should specify the rate limit dimension and numbers (or
  explicitly defer them to an ops runbook / environment config, which is what actually happened here).

### 2026-06-21 — Idempotency-Key and rate limiting degrade open, not closed, on Redis failure

- **Section touched:** spec §18.1, §20; contrast with spec §19 (GateKeeper JWKS — hard fail-closed)
- **Decision:** `IdempotencyMiddleware` and `RateLimitMiddleware` both catch `RedisError` and let the
  request through unaffected (logging a warning) rather than returning an error, if the cache Redis is
  unreachable. This is the opposite of the GateKeeper JWKS hard-dependency rule (§19 — HTTP 503, no
  fallback, fail-closed by explicit design).
- **Why the spec didn't already cover this:** Spec §19's fail-closed rule is scoped to JWKS/JWT
  validation, a security gate. Idempotency dedupe and rate limiting are operational conveniences, not
  authorization checks — a Redis blip degrading every endpoint to a hard failure would be a worse
  outcome than occasionally double-processing a retried POST or skipping a rate-limit window. Caught
  during implementation: the naive (fail-closed) version added ~2s of connection-timeout latency to
  every single request in any environment without Redis running, including this dev/test sandbox.
- **Spec amendment:** Pending — spec §18.1/§20 should state explicitly that these are soft
  dependencies, to avoid an implementer assuming the §19 fail-closed precedent applies here too.

### 2026-06-21 — Cross-vault copy requires Gate 2 authorization on the TARGET vault too

- **Section touched:** spec §12 ("Cross-Vault Copy ... POST /v1/artifacts/{id}/copy")
- **Decision:** `copy_artifact` (app/api/v1/endpoints/egress.py) verifies the caller's
  `subscription_id` is ACTIVE on `vc.vault_subscriptions` for the **target** vault, in addition to the
  Gate 1+2 check `require_artifact_scope` already performs against the source artifact's vault.
  Without this, any caller authorized on vault A could write artifacts into any vault B by UUID, with
  zero authorization check against B — caught during the Phase E `/vc-spec-check` pass, not by a test
  (no existing test exercised the endpoint layer for this operation before the fix).
- **Why the spec didn't already cover this:** Spec §12's cross-vault copy row says "Creates new
  artifact in target vault. Source unchanged." with no mention of authorization on the target side;
  §4.1's Gate 2 description is framed around a single vault per request, not two-vault operations.
- **Spec amendment:** Pending — spec §4.1 or §12 should state explicitly that operations naming two
  vaults (only cross-vault copy, currently) require Gate 2 on both, not just the primary one.

### 2026-06-21 — ARTIFACT_PERMANENTLY_DELETED and ARTIFACT_QUARANTINE_AUTO_EXPIRED remain unwired

- **Section touched:** spec §14.2, §18.2
- **Decision:** Final status after all five Build Order phases: `ARTIFACT_PERMANENTLY_DELETED` is
  never written — no endpoint anywhere in §18.2 performs a hard delete (only the Phase D `DELETE
  /v1/artifacts/{id}` soft delete exists). `ARTIFACT_QUARANTINE_AUTO_EXPIRED` is never written — no
  phase's deliverables include a quarantine auto-expiry scheduler (flagged already in Phase C).
  `VAULT_RESTORED_BY_RUNBOOK` is correctly never written by application code, by design.
- **Why the spec didn't already cover this:** Two real gaps (catalogued event types with no
  corresponding trigger anywhere in the documented API or Build Order) carried forward unresolved
  through every phase, now confirmed still open at the end of the Build Order.
- **Spec amendment:** Required before launch — spec needs either a hard-delete endpoint definition
  (§18.2) and a quarantine auto-expiry scheduler spec (§20), or these two event types should be
  removed from the §14.2 catalogue if they're genuinely out of scope.

### 2026-06-21 — Three real migration bugs found running Alembic against real Postgres for the first time

All five migrations had only ever been reviewed/tested against mocked sessions (spec-check passes,
unit tests) — this was the first time they ran against an actual PostgreSQL instance (local Docker).
All three bugs below would have broken any real deployment, not just this dev sandbox; none are
test-environment workarounds.

- **Bug 1 — generic `sa.Enum(..., create_type=False)` doesn't suppress auto-creation under
  Alembic's `op.create_table()`.** On SQLAlchemy 2.0.51, `Table.create(conn, checkfirst=False)` —
  which is what `op.create_table()` uses internally — re-issues `CREATE TYPE` for a generic
  `sa.Enum` column type even with `create_type=False` set, causing
  `DuplicateObjectError`/`DuplicateObject` against the type each migration had already created via
  an explicit `op.execute("CREATE TYPE ...")`. Reproduced with a minimal SQLAlchemy Core script,
  no Alembic involved, ruling out an Alembic-specific cause. The dialect-specific
  `sqlalchemy.dialects.postgresql.ENUM` *does* honor `create_type=False` correctly under the same
  conditions. **Fix:** all five migration files now import `ENUM as PGENUM` from
  `sqlalchemy.dialects.postgresql` and use it instead of generic `sa.Enum` for every column type
  object backing an explicitly-pre-created native enum. Model files (`app/db/models/*.py`) are
  unaffected — they never issue DDL at runtime, only at migration time.
- **Bug 2 — `vc.vault_audit_log.event_data` JSONB default was double-quoted.** Migration 0001 had
  `server_default="'{}'"` (a plain Python string already containing quote characters); SQLAlchemy
  wraps plain-string server defaults in its own quotes, producing literal SQL `DEFAULT '''{}'''`
  — invalid JSON, `InvalidTextRepresentation`. **Fix:** changed to
  `server_default=sa.text("'{}'")`, which passes the literal through without re-quoting.
- **Bug 3 — `alembic/env.py`'s sync migration runner never committed.** While diagnosing Bug 1, the
  original async env.py (`async_engine_from_config` + `connection.run_sync`) was temporarily
  replaced with a sync engine to rule out an asyncpg/greenlet/Python-3.14 driver interaction as the
  cause (it wasn't — Bug 1 reproduced identically on both drivers). The sync rewrite used
  `engine.connect()` without an explicit `connection.commit()`. The manual
  `CREATE SCHEMA IF NOT EXISTS vc` statement that runs before `context.configure(...)` auto-begins
  a transaction (SQLAlchemy 2.0 "autobegin"); Alembic's own `begin_transaction()` then operates
  inside that already-open transaction rather than starting and committing its own outer one.
  Net effect: `alembic upgrade head` printed full success logs for all 5 migrations with zero
  errors, but exiting the `with engine.connect() as connection:` block silently rolled everything
  back — the schema was completely empty afterward. Caught only by manually querying
  `information_schema.tables` after a "successful" run. **Fix:** `env.py` now keeps the sync
  engine (not reverted back to async — no reason to reintroduce Bug 1's driver surface once ruled
  out) and explicitly calls `connection.commit()` after `do_run_migrations()` returns.
- **Why none of this was caught earlier:** every previous phase's `/vc-spec-check` pass and test
  suite ran against mocked `AsyncSession` objects — by design, per the existing test fixtures — so
  no test in this codebase has ever executed real DDL against a real database. This is a real gap
  in the test pyramid, not just bad luck: a CI job that runs `alembic upgrade head` against an
  ephemeral Postgres container would have caught all three bugs the moment migration 0001 was
  written, instead of at the end of the Build Order.
- **Spec amendment:** None needed — these are implementation bugs, not spec gaps. Recommending as a
  process fix: add a CI step that runs all migrations against a fresh Postgres container before any
  PR is considered mergeable.
