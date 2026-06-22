---
name: vc-spec-check
description: Review the current diff (or a named file/module) against the VaultCore Infrastructure Spec Baseline v1.0 for principle violations, schema drift, and missing audit/event wiring. Use before considering any VaultCore implementation phase done.
---

# VaultCore Spec Check

Verify implementation against `docs/spec/VaultCore_Infrastructure_Spec_Baseline_v1_0.md`
(the authoritative spec) and `CLAUDE.md` (the working-agreement summary). This is a
project-specific correctness review, not a general code-quality pass — `/code-review` is for that.

## What to check, in order

1. **Get the diff.** `git diff` (or `git diff --staged`) against the target branch. If no git repo
   yet, review the named file(s) the user points at.

2. **Domain blindness (Principle 01).** Grep the diff for any branching on what a domain identifier
   *means* — real-estate terms, deal/asset/portfolio/manifestation vocabulary, subscription tier
   names, billing logic. Any such branch is a violation: domain meaning belongs in Layer 2/3, not
   here. Flag every instance with file:line.

3. **Immutable fields.** Confirm `email_slug`, `url_slug`, `vault_id`, `anchor_id`, `owner_user_id`,
   `received_at`, `size_bytes`, `ingress_context` are never targets of an UPDATE/PATCH in the diff
   (spec §3.1, §3.2, §7.1). A PATCH endpoint that accepts these fields must reject them with
   `HTTP 400 IMMUTABLE_FIELD`, not silently ignore or apply them.

4. **Three-gate authorization (§4.1).** For every new or modified vault-scoped endpoint: does it
   validate JWT (Gate 1), subscription_id membership in `vc.vault_subscriptions` with
   `status = ACTIVE` (Gate 2 — skipped only for `POST /v1/vaults`), and role→group→access-level
   (Gate 3) in that order? `NONE` access must return HTTP 404, never 403.

5. **Synchronous ingress gate (§6.2, Principle 04).** Any new ingress path must run malware scan,
   blocked-file-type check, SHA-256 integrity check, 2GB size ceiling, and vault-OPERATIONAL check
   synchronously, *before* any S3 write. No async/deferred/best-effort security checks — that's an
   automatic fail.

6. **Audit + event parity.** Cross-reference every state transition in the diff against spec §13.2
   (event catalogue) and §14.2 (audit catalogue). If a transition is listed in either catalogue, the
   diff must write the audit row AND publish the event in the same transaction/code path — not as a
   follow-up TODO, and audit-log writes specifically must happen pre-commit (events publish
   post-commit, per §13.3).

7. **Append-only tables.** `vc.vault_audit_log`, `vc.vault_status_history`, `vc.quarantine_event`,
   `vc.egress_event`, `vc.artifact_storage_event` rows must never be the target of UPDATE or DELETE
   anywhere in the diff.

8. **Scope correctness (§10.7).** Check every new endpoint's required scope against the table.
   Specifically: `vault:subscription-admin` and `vault:template-admin` must never be reachable by a
   consumer-app code path; `vault:superadmin` actions (ASSIGN CONTEXT) must never be reachable by a
   Management Portal / platform credential; `platform:read` must never appear on anything but the
   three Management Portal endpoints.

9. **GateKeeper hard dependency (§19).** If the diff touches JWKS fetching or JWT validation, confirm
   there is no fail-open / cached-fallback path when `GATEKEEPER_JWKS_URL` is unreachable — it must
   return HTTP 503.

10. **Forbidden endpoints/operations.** Confirm the diff does not introduce: `POST/PATCH
    /v1/vaults/{id}/unseal` (doesn't exist, never will), any code path that deletes vault data or
    artifacts on subscription `INACTIVE`/`REVOKED`, or any write to `restored_at`/`restored_by`/
    `restored_reason` from application code (runbook-only, per §3.1).

11. **Spec drift.** If the diff implements behavior not covered by the spec, it must come with either
    (a) an amendment to the spec doc itself, or (b) a new entry in `docs/SPEC_DRIFT_LOG.md` explaining
    why and linking the pending amendment. Flag undocumented divergence as a defect per Principle 10.

## Output

Report findings as a flat list grouped by severity:
- **Blocking** (violates a non-negotiable principle, missing a gate, missing audit/event wiring)
- **Spec mismatch** (field name/type/nullability differs from the table in the spec)
- **Drift to log** (intentional new behavior not yet captured in spec or drift log)

For each finding: file:line, the spec section it violates, and the minimal fix. Do not propose
unrelated refactors — this is a conformance check, not a style review.
