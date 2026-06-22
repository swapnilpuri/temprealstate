# VaultCore Infrastructure Specification — Baseline v1.0

**ONE ESTATE, INC. · CONFIDENTIAL — Internal Engineering Use Only**

| | |
|---|---|
| Document Owner | Platform Infrastructure Team |
| Primary Audience | Infra Engineer (Workstream A) · CTO · Architecture Owner |
| Version | Baseline v1.0 — First authoritative implementation baseline. Clean-slate specification. No prior VaultCore version is applicable or should be referenced during implementation. |
| Governing Baseline | Enterprise Architecture Baseline v2.0 · June 18, 2026 |
| Companion Documents | Enterprise Architecture Baseline v2.0 · Platform Reference v2.0 · Event Bus Infrastructure Spec v1.0 · GateKeeper Infrastructure Spec v1.0 · VaultCore Consumer Guide v2.1 · Parse Engine Spec v2.1 |
| Status | APPROVED — Authoritative implementation baseline. |
| Date | June 19, 2026 |

> ✅ **GATE SATISFIED** GateKeeper is COMPLETE and OPERATIONAL (2 Fargate tasks, us-east-1, ECS
> cluster `oneestateos-core`). Event Bus Infrastructure Spec v1.0 is APPROVED and envelope schema is
> LOCKED. Both Workstream A pre-requisite gates are satisfied. Implementation may begin.

> ⛔ **CRITICAL** This document supersedes all prior VaultCore specification versions (v3.1, v4.0, v5.0,
> v5.1). No prior version should be consulted during implementation. If a question is not answered in
> this document, raise it with the Architecture Owner before implementing.

> 📐 **RULE** Spec drift is the primary risk to ClaudeCode-driven development. Every implementation
> decision that diverges from this document must be reconciled here before the next ClaudeCode session.
> This document is the single authoritative source for VaultCore behaviour.

---

## 1. Purpose, Scope & Design Principles

### 1.1 What VaultCore Is

VaultCore is a general-purpose, secure artifact vault engine. It provides: persistent vault identity,
controlled artifact ingress with a synchronous security boundary, partitioned safe storage, a generic
access control mechanism, a complete and permanent audit trail, and an event publication surface.

VaultCore has no domain knowledge. It does not know what any anchor record represents. It has no
concept of real estate, deal stages, asset types, portfolio hierarchies, manifestations, subscription
tiers, or billing rules. All domain knowledge belongs to consumer applications and Layer 2
configuration. VaultCore serves any registered trusted application equally — One Estate's own suites
receive no special treatment.

> ℹ **NOTE** Strategic Position: VaultCore is a sellable infrastructure engine licensed as part of the
> Technology Core Bundle (GateKeeper + VaultCore + Parse Engine). GateKeeper is a hard runtime
> dependency — VaultCore cannot function without it. Parse Engine is triggered exclusively by VaultCore
> events. The three components are an indivisible licensing bundle.

### 1.2 Non-Negotiable Design Principles

Any code, design decision, or implementation choice that violates the following principles must be
rejected at review regardless of how the deviation is justified. These principles are not preferences —
they are architectural constraints.

| # | Principle | Specification |
|---|---|---|
| 01 | Domain Blindness | VaultCore contains zero domain-specific logic. No real estate concepts, no business rules, no lifecycle definitions, no portfolio constructs, no manifestation types. All domain meaning lives in consumer applications (Layer 3) and Layer 2 configuration. VaultCore serves opaque anchor IDs, opaque subscription IDs, and opaque context tokens — it never interprets them. |
| 02 | Slug Immutability | `email_slug` and `url_slug` are assigned at vault creation and never changed. VaultCore owns slug generation and uniqueness. Consumer apps provide a suggestion. Any code that modifies slugs after creation is a critical defect. |
| 03 | Parse Engine Never Called Directly | The Parse Engine is triggered exclusively by VaultCore events (`ArtifactReceived`, `ArtifactApprovedFromQuarantine`, `ParseRequested`). No consumer application, API endpoint, or human calls the Parse Engine directly. |
| 04 | Synchronous Blocking Gate | The ingress security gate executes synchronously for every artifact on every channel. An artifact is never written to storage if the gate rejects it. There is no deferred enforcement path. No exceptions, ever. |
| 05 | Append-Only Audit Trail | Audit log records are never updated or deleted. They outlive the vault. A SEALED vault retains its full audit trail permanently. VaultCore stores no real user_ids — only pseudonymous `audit_actor_id`s issued by GateKeeper. |
| 06 | Parse Engine Never Stores Results | The Parse Engine writes a transit S3 object (30-day TTL) and DynamoDB job state (90-day TTL). It never writes parse results permanently. The consumer application must download from `result_ref` and persist parse results to its own persistent data store immediately upon `ParseJobCompleted` receipt. |
| 07 | `platform:read` Is Management Portal Only | The `platform:read` scope is issued exclusively to the Management Portal OAuth client. Never to any consumer application credential. No exception. |
| 08 | SUPER_ADMIN Is a Customer Role | `vault:superadmin` is held by the vault creator (a customer). One Estate staff do not hold `vault:superadmin`. Management Portal credentials cannot perform vault-level superadmin operations on customer vaults. |
| 09 | Complete Layer Independence — Directional | No layer holds credentials to another layer's database. VaultCore (Layer 1A) never calls upward into Layer 3. Layer 3 calling VaultCore REST APIs is correct and expected. The one exception to the directional rule is the Manifest RS256 signature verification at subscription registration — VaultCore fetches Manifest's public key from a JWKS endpoint (not a runtime API call to Manifest, just key verification). |
| 10 | Spec Drift Is the Primary Risk | Any implementation decision not covered in this document must update this document first, then implement. Undocumented divergence is a defect. |
| 11 (EA-P20) | REST vs Event Bus Decision Rule | Synchronous response needed → REST API. Fire-and-forget state change notification → Event Bus. VaultCore uses REST for all ingress operations. VaultCore uses the Event Bus to publish state changes. Never both for the same operation. |
| 12 (EA-P21) | Manifest Is the Sole Layer 3 Event Bus Gateway | No consumer app holds direct Event Bus producer credentials. All Layer 3 publication routes through Manifest. Consumer apps subscribe to VaultCore events but do not publish directly. See Event Bus Infrastructure Spec v1.0 §5. |

---

## 2. Database Architecture

> ⛔ **CRITICAL** VaultCore connects to the SHARED RDS instance `oneestateos-core-db` (account
> 389009238348, us-east-1). VaultCore owns a dedicated database: `vaultcore_db`, schema: `vc`. This is
> NOT a dedicated RDS instance. Do not provision a new RDS instance for VaultCore.

| Service | RDS Instance | Database | Schema |
|---|---|---|---|
| VaultCore | oneestateos-core-db (shared) | vaultcore_db | vc |
| GateKeeper | oneestateos-core-db (shared) | gatekeeper_db | gk |
| Parse Engine | N/A — DynamoDB + S3 only | — | — |
| Consumer Apps | N/A — Supabase | Per-suite project | — |
| Management Portal | N/A — Supabase | oneestateos-portal | — |

> 📐 **RULE** No layer holds credentials to another layer's database. VaultCore's connection string
> points to `vaultcore_db` only. No cross-database foreign keys exist or will exist.

### 2.1 Schema Initialisation

The `vaultcore_db` database and `vc` schema are created by Alembic migrations on first ECS deploy — not
pre-created manually. Connection string in AWS Secrets Manager: `oneestateos/vaultcore/database-url`.
Format: `postgresql://user:password@oneestateos-core-db-host:5432/vaultcore_db?ssl=require`

### 2.2 Internal Foreign Key Map

| Field | References | On Delete |
|---|---|---|
| artifact.vault_id | vc.vault.vault_id | RESTRICT |
| ~~vault_manifestation~~ — REMOVED | Not a VaultCore table. Manifestation tracking is Manifest domain. | — |
| vault_subscriptions.vault_id | vc.vault.vault_id | CASCADE |
| quarantine_event.artifact_id | vc.artifact.artifact_id | RESTRICT — tombstone preserved |
| parse_request.artifact_id | vc.artifact.artifact_id | RESTRICT |
| access_group.vault_id | vc.vault.vault_id | CASCADE |
| access_group_membership.group_id | vc.access_group.group_id | CASCADE |
| named_user_grant.artifact_id | vc.artifact.artifact_id | CASCADE |
| audit_log.vault_id | vc.vault.vault_id | RESTRICT — survives SEALED permanently |
| ingress_alias.vault_id | vc.vault.vault_id | CASCADE |
| vault_partition.vault_id | vc.vault.vault_id | CASCADE |
| access_group_template_group.template_id | vc.access_group_template.template_id | CASCADE |
| access_group_template_membership.group_id | vc.access_group_template_group.group_id | CASCADE |

---

## 3. Vault Identity

Every vault in VaultCore is a single physical record with no type-specific branching. There is one
vault — not a DealVault or AssetVault or EntityVault at the VaultCore layer. Classification of what a
vault represents belongs entirely to consumer applications and Manifest.

> ℹ **NOTE** No Manifestations in VaultCore: VaultCore has no concept of manifestations. Whether a
> vault is serving as a DealVault, AssetVault, or both simultaneously is tracked by Manifest — which
> manages subscription ledgers and can report how many manifestations share a single vault_id.
> VaultCore's only concern is: which subscription_ids are authorized on this vault (§4).

> ℹ **NOTE** No Portfolio in VaultCore: Portfolio organisation is a consumer application construct.
> Which vaults belong to which portfolio is stored and enforced by consumer applications in their own
> Supabase data stores. VaultCore never receives, stores, or validates portfolio identifiers.

### 3.1 vault Table (vc.vault)

| Field | Type | Definition |
|---|---|---|
| vault_id | UUID, PK, immutable | Permanent vault identifier. Generated by VaultCore at creation. Never changes. FK anchor for all artifacts, events, audit records, subscriptions. |
| owner_user_id | UUID, immutable | Pseudonymous platform user identity (GateKeeper audit_actor_id from JWT sub claim) of the user who created this vault. Set at creation. Immutable. Combined with anchor_id as UNIQUE(owner_user_id, anchor_id). This is NOT a suite or app identifier — it is the human whose action triggered vault creation, regardless of which consumer app they used. |
| anchor_id | UUID, immutable | UUID of the anchor record in the consumer's application database. Set at creation. Immutable. VaultCore does not validate anchor existence or legitimacy — consumer responsibility. Stored as an opaque reference. Combined with owner_user_id as UNIQUE(owner_user_id, anchor_id). |
| email_slug | TEXT, UNIQUE, immutable | Base email inbox address prefix assigned by VaultCore. Consumer provides slug_suggestion at creation. VaultCore assigns the final value. Never changes after creation. Max 64 characters — hard limit imposed by RFC 5321 for SMTP local-part. |
| url_slug | TEXT, UNIQUE, immutable | Base web upload URL path assigned by VaultCore. Consumer provides slug_suggestion at creation. VaultCore assigns the final value. Never changes after creation. |
| vault_status | ENUM: OPERATIONAL \| SEALED | Current operational state. Two states only. See §3.4. |
| storage_bytes | BIGINT, default 0 | Running sum of bytes for all ACTIVE artifacts across all subscription contexts sharing this vault. Updated transactionally. Never goes below zero (CHECK constraint). Quarantined artifacts excluded. |
| last_activity_at | TIMESTAMPTZ | Updated on every artifact ingress and egress event. Operational telemetry. |
| consumer_metadata | JSONB, nullable | Arbitrary consumer key-value pairs. VaultCore stores and returns; never reads or interprets. |
| created_at | TIMESTAMPTZ, immutable | Wall-clock time of vault creation. Never updated. |
| sealed_at | TIMESTAMPTZ, nullable | Set when vault_status transitions to SEALED. |
| restored_at | TIMESTAMPTZ, nullable | Set by engineering runbook ONLY on SEALED→OPERATIONAL restoration. Application never writes this field. |
| restored_by | TEXT, nullable | Engineering runbook identity. Application never writes. |
| restored_reason | TEXT, nullable | Runbook justification. Application never writes. |

> 📐 **RULE** UNIQUE(owner_user_id, anchor_id): one physical vault per anchor per account owner. When
> AMS tries to create an AssetVault for an anchor that already has a vault under John's owner_user_id,
> VaultCore returns HTTP 200 with the existing vault_id and the current subscription list — not HTTP
> 409. The consumer app activates its manifestation on the returned vault_id without creating a new
> vault.

### 3.2 Slug Generation — VaultCore Responsibility

VaultCore owns slug uniqueness. Consumer apps provide a suggestion. The slug that VaultCore assigns is
the authoritative value — consumers store what VaultCore returns, not what they suggested.

| Rule | Specification |
|---|---|
| Character set | Lowercase alphanumeric and hyphens only: `[a-z0-9-]`. No spaces, underscores, or special characters. |
| Length | Minimum 3 characters. Maximum 64 characters. The 64-character ceiling on email_slug is a hard constraint imposed by RFC 5321, which limits the local part of an email address to 64 characters. Mail servers compliant with RFC 5321 reject local parts exceeding this limit. The same ceiling applies to url_slug for consistency, though no URL protocol mandates it. |
| Leading/trailing hyphens | Not permitted. |
| Consumer provides | slug_suggestion (optional field in vault creation request). A meaningful, human-readable string derived from the anchor's properties — e.g. "123-main-st-frisco-tx". Not required to be unique. |
| VaultCore assigns | If slug_suggestion is unique: assigned as-is. If taken: VaultCore appends -2, -3 etc. Base is truncated to 61 characters before suffix to stay within the 64-character limit (-2 = 2 chars + hyphen = 3 chars). If no slug_suggestion provided: VaultCore generates from the first 8 characters of anchor_id + random 4-char suffix. |
| Consumer stores | The actual email_slug and url_slug values returned in the vault creation response — not the suggestion. |
| Immutability | Never changed after vault creation. PATCH /v1/vaults/{id} returns HTTP 400 IMMUTABLE_FIELD if slug fields are included. Aliases extend the ingress surface — they do not replace the base slug. |

### 3.3 Vault Creation Transaction

| Step | Actor | Operation | On Failure |
|---|---|---|---|
| 1 | Consumer App | Obtain subscription_id from Manifest before calling VaultCore. VaultCore is never called before a subscription exists. | Do not call VaultCore. Surface subscription error to user. |
| 2 | Consumer App | Validate anchor legitimacy in own database. VaultCore not involved. | Consumer app handles. VaultCore not called. |
| 3 | VaultCore API | Validate required fields: anchor_id present, non-null. Extract owner_user_id from JWT sub claim. Extract subscription_id from JWT subscription_id claim. | HTTP 400 MISSING_REQUIRED_FIELD |
| 4 | VaultCore API | Enforce UNIQUE(owner_user_id, anchor_id). If pair already exists: return existing vault record with subscription list. No new vault created. | HTTP 200 VAULT_EXISTS — body includes vault_id, existing subscriptions. Not an error. |
| 5 | VaultCore API | Resolve slug: validate slug_suggestion format if provided, check global uniqueness, assign variant if needed. | HTTP 400 INVALID_SLUG_FORMAT if suggestion has invalid characters. |
| 6 | VaultCore API | BEGIN TRANSACTION: INSERT vc.vault (owner_user_id from JWT sub, email_slug, url_slug, vault_status=OPERATIONAL). | ROLLBACK. HTTP 500. |
| 7 | VaultCore API | INSERT vc.vault_subscriptions (vault_id, subscription_id from JWT, status=ACTIVE, authorized_by=audit_actor_id). First subscription registered atomically — no window where vault has no authorized subscription. | ROLLBACK. HTTP 500. |
| 8 | VaultCore API | Create root partition in vc.vault_partition (is_root=true). Apply access group template (template_id from request body, or platform default if omitted). | ROLLBACK. HTTP 500. |
| 9 | VaultCore API | INSERT vc.vault_audit_log: VAULT_CREATED + SUBSCRIPTION_AUTHORIZED events. | ROLLBACK. HTTP 500. |
| 10 | VaultCore API | COMMIT. Return vault record (vault_id, email_slug, url_slug, vault_status, storage_bytes, created_at) to consumer. | — |
| 11 | VaultCore (post-commit) | Publish VaultCreated event to Event Bus. NON-BLOCKING — vault fully created regardless of event publication outcome. | Retry asynchronously. Does not roll back vault creation. |

#### POST /v1/vaults — Request Body

| Field | Required | Source | Description |
|---|---|---|---|
| anchor_id | Yes | Consumer app | UUID of the anchor record in consumer's database. Opaque to VaultCore. |
| slug_suggestion | No | Consumer app | Preferred slug. VaultCore assigns final value. Meaningful human-readable string recommended. |
| template_id | No | Consumer app | Access group template to apply at creation. Platform default applied if omitted. |
| consumer_metadata | No | Consumer app | Arbitrary JSONB. Stored and returned as-is. |
| Idempotency-Key | Recommended | Consumer app | UUID header. Same key within 24 hours returns original response without creating a duplicate. |
| subscription_id | — | JWT claim | Extracted from GateKeeper context token. Not a request body field. Recorded atomically at vault creation. |
| owner_user_id | — | JWT sub claim | Extracted from GateKeeper context token. Not a request body field. Set as vault owner. |

### 3.4 Two Vault States — Only

| State | Permitted Operations | Transition Trigger |
|---|---|---|
| OPERATIONAL | All operations: ingress, egress, partition management, access group management, subscription management, parse requests, audit, telemetry. | Default at creation. |
| SEALED (irreversible via API) | Artifact retrieval and download only. Audit and telemetry query. Full vault data export. Zero writes of any kind including new subscription registrations. | Consumer app calls POST /v1/vaults/{id}/seal with vault:admin scope. |

> ⛔ **CRITICAL** `POST /v1/vaults/{id}/unseal` does not exist and will never exist. Seal reversal
> requires an engineering runbook (OQ-4 — pre-launch gate, §22). Sealing is irreversible via API.
> VaultCore never enforces subscription limits, suspends vaults, caps uploads, or deletes data for any
> reason including non-payment.

### 3.5 vault_status_history Table (vc.vault_status_history)

Append-only. Records every vault_status transition. No row is ever updated or deleted.

| Field | Type | Definition |
|---|---|---|
| history_id | UUID, PK, immutable | |
| vault_id | UUID FK → vc.vault | |
| from_status | ENUM, nullable | NULL for the initial OPERATIONAL state set at creation. |
| to_status | ENUM | The new state. |
| triggered_by_audit_actor_id | UUID, nullable | Pseudonymous audit_actor_id. Never a real user_id. |
| triggered_by_event | TEXT, nullable | Event type string if triggered by Event Bus event. |
| reason_code | TEXT, nullable | Consumer-provided reason code. Stored and returned; not interpreted. |
| transitioned_at | TIMESTAMPTZ | |

---

## 4. Vault Subscription Authorization

VaultCore enforces that every vault-scoped API request is made under a subscription that is authorized
on that vault. Subscriptions are issued by Manifest. VaultCore stores which subscription_ids are
authorized on each vault and validates the inbound subscription_id on every request. VaultCore has no
knowledge of what a subscription means, its tier, its billing state, or its resource limits — those are
exclusively Manifest concerns.

> ℹ **NOTE** Trusted App validation (is this app registered and active on the platform?) remains
> entirely at GateKeeper — Trusted App Registry. VaultCore does not maintain a per-vault app
> authorization list. The vault-level gate is subscription-based, not app-based.

### 4.1 Three-Gate Authorization Model

Every vault-scoped VaultCore request passes three sequential gates. All three must pass.

| Gate | Check | Owner | Failure Response |
|---|---|---|---|
| Gate 1 | JWT validity: valid RS256 signature, non-expired claims, correct iss and aud, valid scope for this endpoint, app_id ACTIVE in GateKeeper Trusted App Registry. | GateKeeper (JWT) + VaultCore (validation) | HTTP 401 or HTTP 403 INSUFFICIENT_SCOPE |
| Gate 2 | subscription_id (from JWT context token claim) present in vc.vault_subscriptions for this vault_id with status = ACTIVE. | VaultCore | HTTP 403 SUBSCRIPTION_NOT_AUTHORIZED |
| Gate 3 | User role → access group → access level check for the specific artifact or operation. | VaultCore | HTTP 404 (NONE access) or HTTP 403 INSUFFICIENT_SCOPE |

> 📐 **RULE** Gate 2 is skipped ONLY for POST /v1/vaults (vault creation) because the vault does not
> yet exist. All other vault-scoped endpoints enforce Gate 2 without exception. The vault creation
> endpoint records the subscription atomically — there is no window where a vault exists without an
> authorized subscription.

### 4.2 Where subscription_id Travels

| Request Type | Who Makes It | subscription_id Location |
|---|---|---|
| Vault creation (POST /v1/vaults) | Consumer app on behalf of user | JWT context token claim (subscription_id). Also optionally in request body for explicit confirmation — VaultCore uses the JWT value. |
| All subsequent vault operations | Consumer app on behalf of user | JWT context token claim. GateKeeper embeds subscription_id when user switches context (suite + subscription). No extra header needed. |
| Register additional subscription on existing vault | Manifest service (machine-to-machine) | Request body. Manifest uses client credentials flow — no user context token, no subscription_id in JWT. Manifest passes subscription_id in body with RS256 signature. |
| Subscription status change (INACTIVE/REVOKED) | Manifest service | Request body + RS256 signature. |

### 4.3 vault_subscriptions Table (vc.vault_subscriptions)

| Field | Type | Definition |
|---|---|---|
| id | UUID, PK | |
| vault_id | UUID FK → vc.vault | CASCADE on delete. |
| subscription_id | TEXT | Opaque subscription identifier from Manifest. VaultCore stores; never interprets. UNIQUE(vault_id, subscription_id). |
| authorized_by | UUID | audit_actor_id of the user whose vault creation triggered this entry (for creator subscription), or Manifest service identity (for subsequent registrations). Pseudonymous. |
| authorized_at | TIMESTAMPTZ | |
| status | ENUM: ACTIVE \| INACTIVE \| REVOKED | INACTIVE = temporarily suspended by Manifest (e.g. payment lapse). REVOKED = permanently removed. Neither status deletes vault data or artifacts. Ever. |
| status_changed_at | TIMESTAMPTZ, nullable | Set when status changes from ACTIVE. |
| manifest_signature | TEXT | RS256 signature from Manifest over the registration payload. Stored for audit. Required for all Manifest-initiated registrations (not required for creator subscription registered at vault creation via JWT). |

### 4.4 Manifest Subscription Registration — RS256 Signature Requirement

When Manifest registers an additional subscription on an existing vault, it must include an RS256
signature over the registration payload. VaultCore verifies this signature before writing to
vc.vault_subscriptions. This closes the attack vector where a compromised vault:subscription-admin
credential could inject arbitrary subscription_ids onto vaults.

| Step | Action | On Failure |
|---|---|---|
| 1 | Manifest constructs payload: { vault_id, subscription_id, authorized_at (ISO 8601) }. Signs with Manifest RS256 private key. Includes signature in request body field manifest_signature. | — |
| 2 | VaultCore receives POST /v1/vaults/{id}/subscriptions. Validates JWT has vault:subscription-admin scope. | HTTP 403 INSUFFICIENT_SCOPE |
| 3 | VaultCore fetches Manifest public key from MANIFEST_JWKS_URL. Cache 15-minute TTL in Redis (same pattern as GateKeeper JWKS). | HTTP 503 if MANIFEST_JWKS_URL unreachable |
| 4 | VaultCore verifies RS256 signature over { vault_id, subscription_id, authorized_at } using Manifest public key. | HTTP 401 INVALID_MANIFEST_SIGNATURE |
| 5 | VaultCore checks authorized_at is within acceptable window (±5 minutes of server time) to prevent replay attacks. | HTTP 401 SIGNATURE_EXPIRED |
| 6 | VaultCore writes vc.vault_subscriptions row with status=ACTIVE. Publishes SUBSCRIPTION_AUTHORIZED event. | ROLLBACK. HTTP 500. |

### 4.5 Subscription Status Changes

| Status Change | Trigger | Effect on Vault |
|---|---|---|
| ACTIVE → INACTIVE | Manifest calls PATCH /v1/vaults/{id}/subscriptions/{sub_id} with RS256 signature. Reason: payment lapse, plan change, temporary suspension. | Subsequent API requests carrying this subscription_id receive HTTP 403 SUBSCRIPTION_NOT_AUTHORIZED. Vault and all artifacts remain intact. Other authorized subscriptions on the same vault are unaffected. |
| INACTIVE → ACTIVE | Manifest calls PATCH with RS256 signature. Reason: payment restored, reactivation. | subscription_id becomes valid again. All operations resume. No data recovery needed — data was never deleted. |
| ACTIVE → REVOKED | Manifest calls PATCH with RS256 signature. Reason: account closure, fraud, permanent cancellation. | Permanent. subscription_id can never be re-activated. Row retained for audit. Vault data intact. If all subscriptions on a vault are REVOKED, vault becomes operationally orphaned — OQ-7 (see §21). |

> ⛔ **CRITICAL** VaultCore never deletes vault data in response to subscription status changes.
> INACTIVE and REVOKED are access states — not data states. Data permanence is unconditional.

### 4.6 Subscription API

| Method | Path | Scope | Who Calls | Description |
|---|---|---|---|---|
| POST | /v1/vaults/{id}/subscriptions | vault:subscription-admin | Manifest only | Register additional subscription. RS256 signature required. Not available to consumer apps. |
| PATCH | /v1/vaults/{id}/subscriptions/{sub_id} | vault:subscription-admin | Manifest only | Change status (INACTIVE/ACTIVE/REVOKED). RS256 signature required. |
| GET | /v1/vaults/{id}/subscriptions | vault:admin | Consumer app | List authorized subscriptions on this vault. |

---

## 5. Ingress Alias Registry

A vault's base email_slug provides one permanent ingress address. Consumers provision additional
ingress aliases to support multiple ingress contexts — typically one alias per active manifestation on
the vault. VaultCore maintains the alias registry, routes inbound artifacts to the correct vault, and
stamps arriving artifacts with the alias's context_token. VaultCore does not know what context tokens
mean.

> ℹ **NOTE** Billing consideration: ingress aliases are a consumable resource. A vault receives one
> base slug at creation at no additional cost. Additional aliases beyond a platform-defined threshold
> may be a billable item. See Billing Specification for entitlement rules.

### 5.1 ingress_alias Table (vc.ingress_alias)

| Field | Type | Definition |
|---|---|---|
| alias_id | UUID, PK | |
| vault_id | UUID FK → vc.vault | The vault this alias routes to. CASCADE on delete. |
| alias_slug | TEXT, UNIQUE, immutable | Email address prefix. Immutable once created. Same format rules as vault slugs (§3.2). Same RFC 5321 64-character limit. |
| context_token | TEXT | Consumer-defined string stamped on artifacts arriving via this alias. Stored and stamped; not interpreted by VaultCore. |
| status | ENUM: ACTIVE \| INACTIVE | INACTIVE aliases route to quarantine — not rejected at SMTP. See §5.2. |
| created_at | TIMESTAMPTZ | |
| created_by | UUID | audit_actor_id. Pseudonymous. |
| deactivated_at | TIMESTAMPTZ, nullable | Set when status transitions to INACTIVE. |

### 5.2 Alias Routing Behaviour

| Scenario | VaultCore Behaviour |
|---|---|
| Artifact arrives on base slug (email_slug) | Routed to vault. ingress_context = null. Trusted sender check applies. Proceeds to ingress security gate. |
| Artifact arrives on registered ACTIVE alias | Routed to vault. ingress_context = alias.context_token. Trusted sender check applies. Proceeds to security gate. |
| Artifact arrives on registered INACTIVE alias | Routed to vault quarantine. ingress_context = alias.context_token. quarantine_reason = ALIAS_INACTIVE. No bounce sent to sender. No SMTP rejection. Admin reviews and dispositions via quarantine UI. ArtifactQuarantined event published. |
| Artifact arrives on unregistered address (catchall enabled) | Routed to vault. ingress_context = UNRESOLVED. quarantine_reason = UNRESOLVED_CONTEXT. Enters quarantine regardless of sender trust. |
| Artifact arrives on unregistered address (catchall disabled) | Rejected. UnregisteredIngressAttempt event published. No artifact record created. |
| Address matches no vault | Rejected at platform SMTP layer. No vault event published. See §5.3. |

### 5.3 SMTP Routing Resolution Algorithm

Every inbound email arrives at the platform SMTP gateway (AWS SES). Recipient format:
`{slug}@vault.oneestateos.com`. VaultCore resolves the slug prefix to a vault_id using the following
lookup sequence, stopping at the first match.

| Step | Lookup | Match Result | No Match |
|---|---|---|---|
| 1 | vc.ingress_alias WHERE alias_slug = {prefix} AND status = ACTIVE | Route to alias.vault_id. Stamp ingress_context = alias.context_token. Trusted sender check. Security gate. | Step 2. |
| 2 | vc.ingress_alias WHERE alias_slug = {prefix} AND status = INACTIVE | Route to alias.vault_id. ingress_context = alias.context_token. quarantine_reason = ALIAS_INACTIVE. Skip security gate — goes directly to quarantine. | Step 3. |
| 3 | vc.vault WHERE email_slug = {prefix} | Base slug match. Route to vault. ingress_context = null. Trusted sender check. Security gate. | Step 4. |
| 4 | Account-level catchall check: does this account context have a vault with catchall_enabled = true in consumer_metadata? | Route to catchall vault. ingress_context = UNRESOLVED. quarantine_reason = UNRESOLVED_CONTEXT. Quarantine regardless of sender trust. | Step 5. |
| 5 | No match found. | — | Reject at SMTP. No artifact record. No event published. Full stop. |

> ℹ **NOTE** "Unregistered address for a vault" (Step 4 — catchall) differs from "address matches no
> vault" (Step 5): Step 4 has identified an account context and routes to a designated catch-all vault —
> producing an artifact record with quarantine_reason = UNRESOLVED_CONTEXT. Step 5 produces no record
> at all.

---

## 6. Artifact Ingress

Artifacts enter VaultCore through six channels. All channels converge on the same ingress security
gate. VaultCore's responsibility at ingress: (a) security gatekeeping and (b) artifact record creation
and event publication. Storage entitlement, access group assignment, and parse triggering are consumer
responsibilities driven by VaultCore events.

### 6.1 Ingress Channels

| Channel | Entry Point | Authentication | Context Stamping |
|---|---|---|---|
| Email — base slug | slug@vault.oneestateos.com | Trusted sender check. Trusted → gate. Untrusted → quarantine. | ingress_context = null |
| Email — alias | alias@vault.oneestateos.com | Trusted sender check. Trusted → gate. Untrusted → quarantine. | ingress_context = alias.context_token |
| Web Upload — OAuth | POST /v1/vaults/{id}/artifacts | Valid OAuth token, vault:write scope. | ingress_context = context_token in request body (optional, null if absent) |
| Web Upload — VSUT Token | Tokenised URL from GateKeeper | GateKeeper-signed RS256 VSUT. VaultCore validates stateless via GateKeeper JWKS. Redis revocation check. Max TTL: 30 days. See §6.4. | ingress_context = context_token embedded in VSUT at issuance. REQUIRED. |
| API Upload | POST /v1/vaults/{id}/artifacts | OAuth token, vault:write scope. | ingress_context = context_token in request body (optional, null if absent) |
| Cross-Vault Copy | POST /v1/artifacts/{id}/copy | OAuth token. Egress event on source vault. | ingress_context = consumer-specified in copy request. source_artifact_id and source_vault_id populated. |

### 6.2 Ingress Security Gate — Synchronous & Blocking

> ⛔ **CRITICAL** The security gate executes synchronously for every artifact on every channel. An
> artifact is never written to storage if the gate rejects it. There is no deferred enforcement path.
> This is Principle 04 — absolute, no exceptions.

| Gate Check | Failure Response |
|---|---|
| Malware scan (ClamAV sidecar, synchronous) | HTTP 422 MALWARE_DETECTED. No artifact record created. ArtifactRejected event published. |
| Blocked file type check (MIME type + magic byte inspection — NOT filename extension) | HTTP 422 BLOCKED_FILE_TYPE. Open-format policy: blocked-list only (executables, scripts, MIME/magic byte mismatch). |
| File integrity (SHA-256 hash verification) | HTTP 422 CORRUPT_ARTIFACT. |
| Hard size ceiling: 2 GB per artifact | HTTP 413 ARTIFACT_TOO_LARGE. Non-negotiable infrastructure limit. No artifact larger than 2 GB ingested on any channel. |
| Vault status must be OPERATIONAL | HTTP 409 VAULT_SEALED. |

### 6.3 Post-Gate Artifact Routing

| Condition | artifact_status | quarantine_reason | Next Event |
|---|---|---|---|
| Trusted sender OR authenticated OAuth/VSUT upload | ACTIVE | null | ArtifactReceived published. Parse Engine auto-subscribes and triggers job. |
| Untrusted email sender | QUARANTINED | UNTRUSTED_SENDER | ArtifactQuarantined published. Consumer app notifies admin. |
| INACTIVE alias ingress (arrived via Step 2 of SMTP resolution) | QUARANTINED | ALIAS_INACTIVE | ArtifactQuarantined published. |
| Unregistered address, catchall enabled | QUARANTINED | UNRESOLVED_CONTEXT | ArtifactQuarantined published. ASSIGN CONTEXT required before APPROVE. |
| Consumer app moves ACTIVE artifact back to quarantine | QUARANTINED | CONSUMER_REQUARANTINED | ArtifactReQuarantined published. |

### 6.4 VSUT Token Validation

| Step | Action | On Failure |
|---|---|---|
| 1 | Extract VSUT token from upload request. | HTTP 401 MISSING_TOKEN |
| 2 | Fetch GateKeeper JWKS from GATEKEEPER_JWKS_URL. Cache 15-minute TTL in Redis. | HTTP 503 — hard dependency, no fallback, no fail-open |
| 3 | Validate RS256 signature using GateKeeper public key from JWKS. | HTTP 401 INVALID_TOKEN |
| 4 | Validate claims: exp (not expired), iss (GateKeeper issuer), aud ("vaultcore"), allowed_operation = "UPLOAD". | HTTP 401 INVALID_TOKEN |
| 5 | Validate vault_id claim matches target vault. | HTTP 403 VAULT_MISMATCH |
| 6 | Check Redis revocation: gatekeeper:revoked:vsut:{jti}. 30-day key TTL. | HTTP 401 TOKEN_REVOKED |
| 7 | Extract context_token claim (REQUIRED in all VSUT tokens). Stamp on artifact as ingress_context. | HTTP 400 MISSING_CONTEXT_TOKEN |

---

## 7. Artifact Data Model

### 7.1 artifact Table (vc.artifact)

| Field | Type | Definition |
|---|---|---|
| artifact_id | UUID, PK, immutable | Permanent artifact identifier. Never changes. |
| vault_id | UUID FK → vc.vault, immutable | The vault this artifact belongs to. RESTRICT on delete. |
| partition_id | UUID FK → vc.vault_partition, nullable | Which partition. NULL = root partition. Set by consumer app after ingress via PATCH. |
| access_group_id | UUID FK → vc.access_group, nullable | Set by consumer app after ingress. Unassigned = Unclassified catch-all group. |
| ingress_channel | ENUM | EMAIL_BASE \| EMAIL_ALIAS \| WEB_OAUTH \| WEB_VSUT \| API \| CROSS_VAULT |
| ingress_context | TEXT, nullable, IMMUTABLE | Context token stamped at ingress. NULL if base slug or no context_token specified. Set once at ingress. NEVER modified after. |
| assigned_context | TEXT, nullable | Set by SUPER_ADMIN for ingress_context = UNRESOLVED only. One-time write. Audit logged. |
| effective_ingress_context | COMPUTED (not stored) | COALESCE(assigned_context, ingress_context). Derived at query time. Used by Parse Engine for taxonomy lookup. |
| artifact_status | ENUM | QUARANTINED \| ACTIVE \| SOFT_DELETED \| TOMBSTONE |
| quarantine_reason | TEXT, nullable | Set when artifact enters quarantine: UNTRUSTED_SENDER \| ALIAS_INACTIVE \| UNRESOLVED_CONTEXT \| CONSUMER_REQUARANTINED. Stored; not interpreted. |
| original_filename | TEXT | Filename as received. Stored as-is. |
| mime_type | TEXT | Determined by magic byte inspection at ingress. NOT from filename extension. |
| size_bytes | BIGINT | Set at ingress. Never updated. |
| sha256_hash | TEXT | Computed at ingress. Stored permanently. Used for integrity verification. |
| s3_key | TEXT | S3 object key. Format: {vault_id}/{zone}/{artifact_id}/{original_filename}. zone = quarantine or safe. |
| uploader_audit_actor_id | UUID, nullable | Pseudonymous audit_actor_id. NULL for email ingress (external sender has no GateKeeper identity). |
| sender_address | TEXT, nullable | Sender email for EMAIL_BASE and EMAIL_ALIAS artifacts. NULL for other channels. |
| parent_artifact_id | UUID FK → vc.artifact, nullable | Set on email attachment artifacts referencing the parent .eml artifact. |
| source_vault_id | UUID FK → vc.vault, nullable | Populated on CROSS_VAULT artifacts — source vault. |
| source_artifact_id | UUID FK → vc.artifact, nullable | Populated on CROSS_VAULT artifacts — original artifact_id on source. |
| tags | TEXT[], default '{}' | Append-only array of consumer-defined label strings. NEVER shrinks. Indexed for tag-based filtering. |
| received_at | TIMESTAMPTZ, immutable | Wall-clock time of ingress. Never updated. |
| activated_at | TIMESTAMPTZ, nullable | Set when artifact_status transitions QUARANTINED → ACTIVE. |
| deleted_at | TIMESTAMPTZ, nullable | Set on soft delete. |
| consumer_metadata | JSONB, nullable | Consumer key-value pairs. Stored and returned; not interpreted. |

### 7.2 Artifact Tags

| Rule | Specification |
|---|---|
| Append-only | Tags can only be added. Never removed or modified. Preserves integrity of tag history. |
| Audit logged | Every tag append recorded in vc.vault_audit_log: artifact_id, tag value, audit_actor_id, timestamp. |
| Event published | Every tag append publishes ArtifactTagged to Event Bus. Consumer app evaluates whether a parse recommendation is warranted. |
| No interpretation | VaultCore does not branch on tag values. Tag meaning is entirely consumer-defined. |
| Tag-based filtering | GET /v1/vaults/{id}/artifacts?tag=inspection&tag=2026 — multi-tag filter, AND logic. All specified tags must be present on artifact. Scoped to single vault only. Cross-vault tag search is not a VaultCore capability. |

---

## 8. Quarantine Zone

The quarantine zone is the security boundary between open internet ingress and the safe zone.
Quarantined artifacts are isolated in a separate S3 prefix (dedicated IAM policy, main VaultCore role
cannot read it), not counted in storage_bytes, not visible to roles below Admin, and parse is never
triggered on quarantined artifacts.

### 8.1 Quarantine Disposition Actions

| Action | Scope | Pre-condition | Result |
|---|---|---|---|
| APPROVE | vault:admin | artifact_status = QUARANTINED. If quarantine_reason = UNRESOLVED_CONTEXT, ASSIGN CONTEXT must be completed first. | QUARANTINED → ACTIVE. ArtifactApprovedFromQuarantine published. Parse Engine auto-triggers. |
| REJECT | vault:admin | artifact_status = QUARANTINED. | QUARANTINED → TOMBSTONE. S3 object permanently deleted. ArtifactRejectedFromQuarantine published. |
| TRUST SENDER | vault:admin | EMAIL_BASE or EMAIL_ALIAS ingress only. | Sender address/domain added to vc.trusted_sender_whitelist for this vault. Current artifact APPROVED. Future artifacts from this sender bypass quarantine. |
| ASSIGN CONTEXT | vault:superadmin | ingress_context = UNRESOLVED only. One-time write. | assigned_context set on artifact. Audit logged. Does NOT auto-approve. APPROVE now enabled. |
| RE-QUARANTINE | vault:admin | artifact_status = ACTIVE. Any channel. | ACTIVE → QUARANTINED. quarantine_reason = CONSUMER_REQUARANTINED. ArtifactReQuarantined published. |

> ⚠ **WARNING** ASSIGN CONTEXT requires vault:superadmin scope — a CUSTOMER role held by the vault
> creator/owner. One Estate staff do not hold vault:superadmin. Management Portal credentials cannot
> perform ASSIGN CONTEXT on customer vaults.

### 8.2 quarantine_event Table (vc.quarantine_event)

Append-only. Retained permanently — quarantine history survives vault sealing and artifact deletion.

| Field | Type | Definition |
|---|---|---|
| event_id | UUID, PK | |
| artifact_id | UUID FK → vc.artifact | RESTRICT — tombstone preserved after artifact deletion. |
| vault_id | UUID FK → vc.vault | |
| quarantine_reason | TEXT | UNTRUSTED_SENDER \| ALIAS_INACTIVE \| UNRESOLVED_CONTEXT \| CONSUMER_REQUARANTINED |
| sender | TEXT, nullable | Sender address for email ingress artifacts. |
| original_filename | TEXT | |
| decision | ENUM | APPROVED \| REJECTED \| AUTO_EXPIRED \| PENDING |
| decided_by | UUID, nullable | audit_actor_id. NULL for auto-expiry. |
| decided_at | TIMESTAMPTZ, nullable | NULL while PENDING. |
| assigned_context_value | TEXT, nullable | Context value assigned via ASSIGN CONTEXT before approval, if applicable. |

---

## 9. Vault Partitions (Safe Zone)

The safe zone supports consumer-defined partitions — named subdivisions that organise artifacts.
VaultCore stores partition definitions and enforces membership rules. VaultCore has no opinion on
partition names or structure.

### 9.1 vault_partition Table (vc.vault_partition)

| Field | Type | Definition |
|---|---|---|
| partition_id | UUID, PK | |
| vault_id | UUID FK → vc.vault | |
| partition_name | TEXT | Consumer-defined. Stored and returned; not interpreted. UNIQUE within the vault. |
| parent_partition_id | UUID FK → vc.vault_partition, nullable | Supports nested hierarchies. NULL for top-level partitions and root partition. |
| is_root | BOOLEAN, default false | True only for the system-created root partition. Cannot be set by consumers via API. |
| created_at | TIMESTAMPTZ | |
| created_by | UUID | audit_actor_id. Pseudonymous. |
| consumer_metadata | JSONB, nullable | Consumer-defined partition attributes. Stored and returned; not interpreted. |

| Partition Rule | Specification |
|---|---|
| Root partition | Every vault has one system-created root partition. Artifacts not assigned to a consumer-defined partition live here (partition_id = NULL on artifact record). |
| One partition per artifact | An artifact belongs to exactly one partition at any time. |
| Reassignment | Artifacts can be moved between partitions. Movement audit logged (ARTIFACT_PARTITION_MOVED). |
| Nested depth | Supported to arbitrary depth. No VaultCore depth limit. Consumer may define limits in application layer. |
| Deletion guard | A partition with artifacts cannot be deleted. Move or delete artifacts first. Root partition is never deletable. |

---

## 10. Access Control Primitives

VaultCore provides a generic access control mechanism. It defines the structure: groups,
memberships, templates, grants, and the effective group resolution algorithm. It does not define group
names, role names, or what access levels mean in any consuming application. Those are consumer
responsibilities.

### 10.1 Core Primitives

| Primitive | Description |
|---|---|
| Access Group | A named collection of roles with defined access levels. Artifacts are assigned to exactly one access group. Group names are consumer-defined strings. VaultCore stores and enforces; does not interpret. |
| Role | A consumer-defined role label from the JWT. VaultCore stores role labels and matches them to membership rows. Unrecognised role labels are silently treated as NONE access — not an error. |
| Access Level | ENUM: FULL \| CONFIGURABLE \| NONE. Three values only. Consumer maps their role semantics to these levels. NONE access returns HTTP 404 — never 403. VaultCore never reveals the existence of an artifact to a NONE-access role. |
| Template | A saved access group configuration applied to vaults at creation or via explicit sync. Two scopes: PLATFORM (One Estate engineering only) and CONSUMER (consumer app defined). See §10.3. |
| Named User Grant | Surgical per-artifact access override for a specific user. Time-limited (max 90 days). Audit logged. Revocable. Overrides group membership — takes highest precedence in the resolution algorithm. |

### 10.2 Effective Group Resolution Algorithm

On every artifact access request, VaultCore resolves access in this priority order. The result is
materialised and cached in Redis per vault per user. Cache invalidated on ACCESS_GROUP_MODIFIED and
NAMED_GRANT_REVOKED events.

| Priority | Check | Result |
|---|---|---|
| 1 (highest) | Named User Grant: does a non-expired grant exist for (this user + this artifact)? | YES → apply grant's access_level. Skip all remaining steps. |
| 2 | Access Group: what group does this artifact belong to? What is this user's role_label (from JWT)? | Look up access_level for (group + role_label) in vc.access_group_membership. |
| 3 | access_level = FULL | Proceed. Return artifact. |
| 4 | access_level = CONFIGURABLE | Proceed. Return artifact. Consumer app enforces which features are available. |
| 5 | access_level = NONE | Return HTTP 404. Never HTTP 403. Never reveal artifact existence. |
| 6 (lowest) | role_label not found in group membership matrix | Treat as NONE. Return HTTP 404. No error about unrecognised role. |

### 10.3 Access Group Templates

Templates eliminate repetitive post-creation access group setup. Template definitions reside in
VaultCore (vc.access_group_template). Two tiers:

| Tier | Scope | Who Creates / Modifies | Can Consumer Apps Reference It? |
|---|---|---|---|
| PLATFORM | All consumers | One Estate engineering team only. Created via vault:template-admin scope or CDK migration at app onboarding. Consumer apps cannot modify platform templates. | Yes — any consumer app can reference any platform template at vault creation. |
| CONSUMER | Owning app only | Consumer app via vault:admin scope. Created from scratch or by cloning any platform template or own template. | Only the owning app (owner_app_id on template record matches requesting app_id). No cross-consumer template access. |

> ℹ **NOTE** Subscription-driven template selection: VaultCore does not implement a third
> subscription-level template tier. If different subscription plans warrant different access
> configurations (e.g. Power plan vs Essentials plan), the consumer app selects the appropriate
> platform or consumer template at vault creation time and passes template_id in the request body.
> VaultCore applies whatever template_id it receives — domain-blind.

### 10.4 Template Tables

**vc.access_group_template**

| Field | Type | Definition |
|---|---|---|
| template_id | UUID, PK | |
| template_name | TEXT | Human-readable name. |
| template_scope | ENUM: PLATFORM \| CONSUMER | |
| owner_app_id | UUID, nullable | NULL for PLATFORM templates. app_id of the consumer app that owns this template. |
| cloned_from_template_id | UUID FK → vc.access_group_template, nullable | Set if created by cloning. Audit reference only — no live dependency. |
| created_at | TIMESTAMPTZ | |
| created_by | UUID | audit_actor_id. Pseudonymous. |
| is_active | BOOLEAN | Inactive templates cannot be referenced at vault creation. |

**vc.access_group_template_group**

| Field | Type | Definition |
|---|---|---|
| group_id | UUID, PK | |
| template_id | UUID FK → vc.access_group_template | CASCADE on delete. |
| group_name | TEXT | Consumer-defined. Opaque to VaultCore. |
| sort_order | INTEGER | Display ordering hint. Stored and returned; not interpreted. |

**vc.access_group_template_membership**

| Field | Type | Definition |
|---|---|---|
| membership_id | UUID, PK | |
| group_id | UUID FK → vc.access_group_template_group | CASCADE on delete. |
| role_label | TEXT | Consumer-defined role string. |
| access_level | ENUM: FULL \| CONFIGURABLE \| NONE | |

### 10.5 Template Rules

| Rule | Specification |
|---|---|
| Template isolation | A consumer app cannot reference a template owned by another consumer. VaultCore enforces at vault creation: if template_scope = CONSUMER and template.owner_app_id ≠ requesting app_id → HTTP 403 TEMPLATE_NOT_ACCESSIBLE. |
| Clone operation | POST /v1/access-group-templates/clone copies all template_group and template_membership rows into a new CONSUMER template owned by the requesting app. The clone is fully independent — changes to the source do not propagate. |
| Non-retroactive | Template changes do not affect vaults already created from that template. Existing vaults' access groups are materialised copies, not live references. Use the template sync endpoint to explicitly propagate changes. |
| Template sync | PATCH /v1/vaults/{id}/access-groups/sync-template — re-applies a template to an existing vault's access groups. When a vault-local group diverges from its source template, template_sync_status = DRIFTED (informational only — does not block operations). |
| PLATFORM template protection | vault:template-admin scope required to create or modify PLATFORM templates. Consumer apps never hold this scope. |

### 10.6 Template API

| Method | Path | Scope | Description |
|---|---|---|---|
| POST | /v1/access-group-templates | vault:admin | Create consumer template from scratch. |
| POST | /v1/access-group-templates/clone | vault:admin | Clone from platform or own template. |
| GET | /v1/access-group-templates | vault:read | List accessible templates (platform + own consumer templates). |
| GET | /v1/access-group-templates/{id} | vault:read | Get template detail including all groups and memberships. |
| PATCH | /v1/access-group-templates/{id}/memberships/{id} | vault:admin | Update a membership row. Consumer templates only. |
| DELETE | /v1/access-group-templates/{id} | vault:admin | Deactivate (is_active=false). Consumer templates only. Cannot delete platform templates. |

### 10.7 OAuth Scopes

| Scope | Who Holds It | Permitted Operations |
|---|---|---|
| vault:create | Consumer app OAuth client | POST /v1/vaults |
| vault:read | Consumer app OAuth client | All GET operations on vaults and artifacts. |
| vault:write | Consumer app OAuth client | Artifact upload, PATCH on artifacts and partitions. |
| vault:admin | Consumer app OAuth client | Quarantine disposition, access group management, aliases, trusted senders, sealing, parse requests, template clone/create/deactivate. |
| vault:superadmin | Customer OWNER (vault creator) | ASSIGN CONTEXT on UNRESOLVED artifacts. Customer role — not One Estate staff. |
| vault:subscription-admin | Manifest service credential ONLY | Register and update vault subscriptions. Consumer apps never hold this scope. |
| vault:template-admin | Management Portal + engineering tooling ONLY | Create and modify PLATFORM-scoped templates. Consumer apps never hold this scope. |
| platform:read | Management Portal ONLY | Cross-vault list, aggregate metrics, user registry. Never issued to consumer apps. |

---

## 11. Storage Telemetry

VaultCore tracks storage consumption at the artifact level and publishes storage events. Consumer apps
use this telemetry to enforce plan-level storage limits. VaultCore enforces only the hard 2 GB
per-artifact ceiling. All vault-level and subscription-level storage limits are consumer and Manifest
responsibilities. Storage is shared across all subscriptions (manifestations) on a physical vault.

| Metric | Source | Notes |
|---|---|---|
| Total vault bytes | vc.vault.storage_bytes | Sum of size_bytes for all ACTIVE artifacts. Quarantined artifacts excluded. Shared across all subscriptions on this vault. |
| Per-artifact bytes | vc.artifact.size_bytes | Set at ingress. Never updated. |
| Storage event log | vc.artifact_storage_event | INSERT on every storage change. Append-only. Authoritative record for billing reconciliation. |

### 11.1 artifact_storage_event Table (vc.artifact_storage_event)

| Field | Type | Definition |
|---|---|---|
| event_id | UUID, PK | |
| vault_id | UUID FK → vc.vault | |
| artifact_id | UUID FK → vc.artifact | |
| bytes_delta | BIGINT | Positive for uploads, negative for soft-deletes. |
| event_type | ENUM | UPLOAD \| SOFT_DELETE \| QUARANTINE_REJECT |
| occurred_at | TIMESTAMPTZ | |

| Limit | Value | Enforcement |
|---|---|---|
| Max artifact size | 2 GB | Hard limit. Enforced synchronously at ingress security gate. Non-negotiable. |
| Max vault storage | No hard limit | Consumer app enforces subscription storage limits. VaultCore exposes telemetry only. |

---

## 12. Artifact Egress

| Operation | Endpoint | Auth | Description |
|---|---|---|---|
| Single download | GET /v1/artifacts/{id}/download | vault:read | Pre-signed S3 URL, 15-minute TTL. One ArtifactEgressed event. |
| Batch download | POST /v1/vaults/{id}/artifacts/download-batch | vault:read | ZIP archive. One ArtifactEgressed event per artifact in batch. |
| Email share | POST /v1/artifacts/{id}/share | vault:admin | Sends artifact via platform email. Consumer responsible for SES config. |
| Cross-vault copy | POST /v1/artifacts/{id}/copy | vault:admin | Creates new artifact in target vault. Source unchanged. ArtifactEgressed on source. ArtifactReceived on target. |

### 12.1 egress_event Table (vc.egress_event)

Append-only. Written BEFORE the egress operation executes — if the write fails, the operation does not
proceed.

| Field | Type | Definition |
|---|---|---|
| event_id | UUID, PK | |
| vault_id | UUID FK → vc.vault | Source vault. |
| artifact_id | UUID FK → vc.artifact | |
| user_id | UUID | audit_actor_id. Pseudonymous. |
| operation_type | ENUM | DOWNLOAD \| BATCH_DOWNLOAD \| EMAIL_SHARE \| CROSS_VAULT_COPY |
| target_email | TEXT, nullable | EMAIL_SHARE operations. |
| target_vault_id | UUID FK → vc.vault, nullable | CROSS_VAULT_COPY operations. |
| occurred_at | TIMESTAMPTZ | |

---

## 13. Event Bus

VaultCore publishes typed events to the platform Event Bus on every significant vault and artifact
operation. VaultCore is a publisher only — it does not subscribe to any Event Bus events. The Parse
Engine and consumer applications subscribe to VaultCore events.

> ℹ **NOTE** Technology: Phase 1 — Redis Streams on oneestateos-cache (already deployed). Phase 2 —
> Apache Kafka (AWS MSK) when daily event volume exceeds ~500K. Both phases use the same event
> envelope schema. Migration is non-breaking for all consumers — no consumer code changes on Phase 1 →
> Phase 2.

> 📐 **RULE** Event Envelope Schema, Consumer Authentication, and Consumer Event Handling Patterns
> are defined in Event Bus Infrastructure Specification v1.0. Do not implement from this section —
> implement from the Event Bus Spec. Sections §13.1 and §13.2 below are reference summaries only.

### 13.1 Event Envelope — Reference Summary

Authoritative schema: Event Bus Infrastructure Spec v1.0 §3. schema_version is currently "1".
VaultCore uses the standard envelope without deviation.

| Field | Type | Notes |
|---|---|---|
| event_id | UUID | Primary idempotency key. Consumers MUST check before processing. |
| event_type | TEXT | See §13.2 catalogue. |
| schema_version | TEXT | Current: "1". Defined by Event Bus Spec — do not hardcode independently. |
| publisher | TEXT | "vaultcore" for all VaultCore-published events. |
| occurred_at | TIMESTAMPTZ | ISO 8601 UTC. |
| trace_id | UUID | Generated at VaultCore ingress. Propagated through all downstream events including Parse Engine events. Used for AWS X-Ray distributed tracing. |
| vault_id | UUID | Stream key / Kafka partition key. Events for a vault arrive in order. |
| artifact_id | UUID, nullable | Populated for artifact-level events. |
| audit_actor_id | UUID, nullable | Pseudonymous. Never a real user_id. NULL for automated operations. |
| payload | JSONB | Event-specific data. See §13.2. |

> ℹ **NOTE** Consumer authentication (Redis ACL per consumer group) and consumer handling patterns
> (idempotency, dead letter queue, acknowledge-after-persist) are specified in Event Bus Infrastructure
> Spec v1.0 §6, §7, and §9.

### 13.2 VaultCore Event Catalogue

| Event Type | Published When | Primary Subscribers | Key Payload Fields |
|---|---|---|---|
| VaultCreated | New vault committed to vc.vault. | Consumer App, Manifest | vault_id, owner_user_id, anchor_id, email_slug, url_slug, subscription_id (creator subscription) |
| SubscriptionAuthorized | New subscription registered on vault via vc.vault_subscriptions. | Manifest | vault_id, subscription_id |
| SubscriptionStatusChanged | Subscription status changed (INACTIVE/ACTIVE/REVOKED). | Manifest, Consumer App | vault_id, subscription_id, new_status, previous_status |
| ArtifactReceived | Artifact passes security gate → ACTIVE. | Parse Engine, Consumer App | artifact_id, ingress_channel, ingress_context, size_bytes, mime_type, sha256_hash |
| ArtifactQuarantined | Artifact enters quarantine. | Consumer App | artifact_id, ingress_channel, sender_address, quarantine_reason |
| ArtifactApprovedFromQuarantine | Admin approves quarantined artifact → ACTIVE. | Parse Engine, Consumer App | artifact_id, effective_ingress_context, approved_by (audit_actor_id) |
| ArtifactRejectedFromQuarantine | Admin rejects → TOMBSTONE. | Consumer App | artifact_id, rejected_by (audit_actor_id) |
| ArtifactReQuarantined | ACTIVE artifact moved back to QUARANTINE. | Consumer App | artifact_id, requarantined_by (audit_actor_id), quarantine_reason |
| ArtifactTagged | Tag appended to artifact.tags[]. | Consumer App | artifact_id, tag_added, tags (full array after append) |
| ParseRequested | Consumer called POST /v1/artifacts/{id}/parse-requests. | Parse Engine | artifact_id, parse_request_id, taxonomy_config_id, effective_ingress_context |
| ArtifactEgressed | Any egress operation executed. | Consumer App | artifact_id, operation_type, egressed_by (audit_actor_id) |
| VaultSealed | Vault → SEALED. | Consumer App, Manifest | vault_id, sealed_by (audit_actor_id) |
| AccessGroupModified | Access group membership or config changed. | Consumer App | vault_id, group_id, modification_type |

### 13.3 VaultCore Publication Guarantee

VaultCore publishes events post-commit only — after the database transaction commits successfully.
Event publication is at-least-once. Consumers must implement idempotency on event_id. Events for a
given vault_id are ordered (Redis Streams key / Kafka partition key = vault_id). Failed publications are
retried with exponential backoff. Event publication failure never rolls back a committed database
transaction.

---

## 14. Audit Trail

> ⛔ **CRITICAL** VaultCore stores no real user_ids anywhere in the audit trail. All user references
> use pseudonymous audit_actor_ids issued by GateKeeper. On GDPR erasure: the audit_identity_map entry
> in gatekeeper_db is deleted. VaultCore audit records become permanently anonymous. The audit trail is
> never modified — GDPR compliance via pseudonymisation per GDPR Art. 4(5).

### 14.1 vault_audit_log Table (vc.vault_audit_log)

| Field | Type | Definition |
|---|---|---|
| log_id | UUID, PK, immutable | |
| vault_id | UUID FK → vc.vault | RESTRICT. Audit log survives vault SEALED status permanently. |
| audit_actor_id | UUID | Pseudonymous. From GateKeeper audit identity map. Never a real user_id. |
| event_type | TEXT | See §14.2. |
| artifact_id | UUID, nullable | Retained as a value even after artifact deletion. |
| event_data | JSONB | Event-specific structured context. |
| occurred_at | TIMESTAMPTZ | Indexed for time-range queries. |

### 14.2 Audit Event Type Catalogue

| Event Type | Triggered By |
|---|---|
| VAULT_CREATED | Vault provisioned |
| VAULT_SEALED | vault_status → SEALED |
| VAULT_RESTORED_BY_RUNBOOK | vault_status → OPERATIONAL from SEALED. Engineering runbook ONLY. NEVER written by application code. NEVER published to Event Bus. |
| SUBSCRIPTION_AUTHORIZED | New subscription registered on vault |
| SUBSCRIPTION_STATUS_CHANGED | Subscription status changed |
| ALIAS_CREATED | New ingress alias registered |
| ALIAS_DEACTIVATED | Ingress alias status → INACTIVE |
| ARTIFACT_RECEIVED | Artifact accepted through security gate → ACTIVE |
| ARTIFACT_QUARANTINED | Artifact enters quarantine |
| ARTIFACT_QUARANTINE_APPROVED | Admin approves quarantined artifact |
| ARTIFACT_QUARANTINE_REJECTED | Admin rejects quarantined artifact → TOMBSTONE |
| ARTIFACT_QUARANTINE_AUTO_EXPIRED | Quarantine auto-expiry fires |
| ARTIFACT_CONTEXT_ASSIGNED | SUPER_ADMIN sets assigned_context on UNRESOLVED artifact |
| ARTIFACT_TAGGED | Tag appended to artifact.tags[] |
| ARTIFACT_RE_QUARANTINED | Consumer app moves ACTIVE artifact back to QUARANTINE |
| PARSE_REQUESTED | Admin accepted parse recommendation — POST /v1/artifacts/{id}/parse-requests called |
| ARTIFACT_PARTITION_MOVED | Artifact moved to different partition |
| ARTIFACT_DOWNLOADED | Single artifact download |
| ARTIFACT_BATCH_DOWNLOADED | Batch download |
| ARTIFACT_EMAIL_SHARED | Email share egress |
| ARTIFACT_CROSS_VAULT_COPIED | Cross-vault copy |
| ARTIFACT_SOFT_DELETED | Artifact soft-deleted |
| ARTIFACT_PERMANENTLY_DELETED | Hard delete executed |
| PARTITION_CREATED | New partition created |
| PARTITION_DELETED | Partition deleted |
| ACCESS_GROUP_CREATED | New access group created on vault |
| ACCESS_GROUP_MODIFIED | Access group membership modified |
| ACCESS_GROUP_TEMPLATE_SYNCED | Template synced to vault |
| TEMPLATE_CREATED | New consumer template created |
| TEMPLATE_CLONED | Consumer template cloned from source template |
| TEMPLATE_DEACTIVATED | Consumer template deactivated |
| TRUSTED_SENDER_ADDED | Entry added to trusted_sender_whitelist |
| TRUSTED_SENDER_REMOVED | Entry removed from trusted_sender_whitelist |
| NAMED_GRANT_CREATED | Named user grant created |
| NAMED_GRANT_REVOKED | Named user grant revoked or expired |
| VAULT_DATA_EXPORTED | Full vault data export executed |

---

## 15. Parse Request Handling

VaultCore manages parse requests as first-class records. Consumer applications call the parse request
endpoint when an artifact should be re-parsed (e.g. after a new tag is applied or after prior parse
results have expired). VaultCore creates the parse_request record, publishes ParseRequested to the
Event Bus, and the Parse Engine auto-subscribes to trigger the job.

> ℹ **NOTE** Artifact permanence: artifacts stored in VaultCore S3 (vaultcore-artifacts-prod) are
> permanent and never subject to TTL or retention limits. Re-parse is always available via POST
> /v1/artifacts/{id}/parse-requests regardless of whether prior parse results have expired. Parse
> result delivery resilience provisions (transit TTL, DynamoDB job state, at-least-once delivery) are
> specified in Parse Engine Infrastructure Spec v2.1 — not restated here.

### 15.1 parse_request Table (vc.parse_request)

| Field | Type | Definition |
|---|---|---|
| request_id | UUID, PK | |
| artifact_id | UUID FK → vc.artifact | RESTRICT. |
| vault_id | UUID FK → vc.vault | |
| context_token | TEXT | Consumer-defined context token identifying which taxonomy to apply. Stored and forwarded to Parse Engine in ParseRequested event; not interpreted by VaultCore. |
| taxonomy_config_id | TEXT | Consumer-provided taxonomy configuration reference. Passed through in ParseRequested event payload. |
| requested_by | UUID | audit_actor_id. Pseudonymous. |
| requested_at | TIMESTAMPTZ | |
| triggered_by_tag | TEXT, nullable | Tag value that triggered the recommendation leading to this request. Stored for audit traceability. |
| status | ENUM | PENDING \| PROCESSING \| COMPLETED \| FAILED |

---

## 16. Trusted Sender Whitelist

| Field | Type | Definition |
|---|---|---|
| whitelist_id | UUID, PK | |
| vault_id | UUID FK → vc.vault | Vault-scoped. CASCADE on delete. |
| sender_pattern | TEXT | Exact email address OR @domain.com suffix pattern (domain patterns begin with @). |
| added_by | UUID | audit_actor_id. Pseudonymous. |
| added_at | TIMESTAMPTZ | |

---

## 17. Named User Grants

Surgical per-artifact access overrides for specific users, regardless of their access group membership.
Used for temporary external collaborator access, legal hold access, or any scenario requiring one-off
artifact-level permission. Maximum 90 days. No permanent grants via this mechanism.

| Field | Type | Definition |
|---|---|---|
| grant_id | UUID, PK | |
| artifact_id | UUID FK → vc.artifact | CASCADE on delete. |
| vault_id | UUID FK → vc.vault | |
| grantee_audit_actor_id | UUID | Pseudonymous identifier of the user receiving the grant. |
| access_level | ENUM: FULL \| CONFIGURABLE \| NONE | |
| granted_by | UUID | audit_actor_id. Pseudonymous. |
| granted_at | TIMESTAMPTZ | |
| expires_at | TIMESTAMPTZ | Maximum 90 days from granted_at. Required field. |
| revoked_at | TIMESTAMPTZ, nullable | Set on explicit revocation before expiry. |
| revoked_by | UUID, nullable | audit_actor_id. Pseudonymous. |

---

## 18. API Reference

### 18.1 Conventions

| Convention | Specification |
|---|---|
| Base URL | https://api.[platform domain]/v1 |
| Authentication | OAuth 2.0 JWT bearer tokens issued by GateKeeper. Required scope varies by endpoint (§10.7). |
| JWT Validation | VaultCore validates every inbound JWT via GateKeeper JWKS (GATEKEEPER_JWKS_URL, 15-minute Redis cache). Extracts owner_user_id (sub claim), audit_actor_id (sub claim), app_id, subscription_id, scope. |
| Gate 2 — Subscription | subscription_id from JWT context token claim checked against vc.vault_subscriptions for every vault-scoped endpoint except POST /v1/vaults. |
| Idempotency | All POST endpoints accept Idempotency-Key header (UUID). Same key within 24 hours returns original response without creating a duplicate. |
| Pagination | Cursor-based: limit (default 50, max 200), cursor (opaque string). Response includes next_cursor (null if no further pages). |
| Error envelope | { error: { code: string, message: string, details: object \| null } } |
| Timestamps | ISO 8601 UTC throughout. |

### 18.2 Endpoint Summary

| Resource | Method | Path | Scope |
|---|---|---|---|
| Vault | POST | /v1/vaults | vault:create |
| Vault | GET | /v1/vaults/{id} | vault:read |
| Vault | PATCH | /v1/vaults/{id} | vault:write — consumer_metadata only |
| Vault | POST | /v1/vaults/{id}/seal | vault:admin |
| Vault | GET | /v1/vaults/{id}/telemetry | vault:read |
| Vault | GET | /v1/vaults/{id}/export | vault:admin |
| Subscription | POST | /v1/vaults/{id}/subscriptions | vault:subscription-admin (Manifest only) + RS256 signature |
| Subscription | PATCH | /v1/vaults/{id}/subscriptions/{sub_id} | vault:subscription-admin (Manifest only) + RS256 signature |
| Subscription | GET | /v1/vaults/{id}/subscriptions | vault:admin |
| Ingress Alias | POST | /v1/vaults/{id}/aliases | vault:admin |
| Ingress Alias | GET | /v1/vaults/{id}/aliases | vault:read |
| Ingress Alias | PATCH | /v1/vaults/{id}/aliases/{alias_id} | vault:admin |
| Ingress Alias | DELETE | /v1/vaults/{id}/aliases/{alias_id} | vault:admin |
| Artifact | POST | /v1/vaults/{id}/artifacts | vault:write |
| Artifact | GET | /v1/vaults/{id}/artifacts?tag=X&tag=Y | vault:read — tag filter: AND logic, single vault scope |
| Artifact | GET | /v1/artifacts/{id} | vault:read |
| Artifact | PATCH | /v1/artifacts/{id} | vault:write |
| Artifact | DELETE | /v1/artifacts/{id} | vault:write |
| Artifact | GET | /v1/artifacts/{id}/download | vault:read |
| Artifact | POST | /v1/vaults/{id}/artifacts/download-batch | vault:read |
| Artifact | POST | /v1/artifacts/{id}/share | vault:admin |
| Artifact | POST | /v1/artifacts/{id}/copy | vault:admin |
| Artifact | POST | /v1/artifacts/{id}/tags | vault:write |
| Artifact | POST | /v1/artifacts/{id}/quarantine | vault:admin |
| Quarantine | GET | /v1/vaults/{id}/quarantine | vault:admin |
| Quarantine | POST | /v1/quarantine/{id}/approve | vault:admin |
| Quarantine | POST | /v1/quarantine/{id}/reject | vault:admin |
| Quarantine | POST | /v1/quarantine/{id}/trust-sender | vault:admin |
| Quarantine | POST | /v1/quarantine/{id}/assign-context | vault:superadmin |
| Partition | POST | /v1/vaults/{id}/partitions | vault:write |
| Partition | GET | /v1/vaults/{id}/partitions | vault:read |
| Partition | PATCH | /v1/vaults/{id}/partitions/{partition_id} | vault:write |
| Partition | DELETE | /v1/vaults/{id}/partitions/{partition_id} | vault:admin |
| Access Group | POST | /v1/vaults/{id}/access-groups | vault:admin |
| Access Group | GET | /v1/vaults/{id}/access-groups | vault:read |
| Access Group | PATCH | /v1/vaults/{id}/access-groups/{group_id} | vault:admin |
| Access Group | DELETE | /v1/vaults/{id}/access-groups/{group_id} | vault:admin |
| Access Group | POST | /v1/vaults/{id}/access-groups/{group_id}/members | vault:admin |
| Access Group | PATCH | /v1/vaults/{id}/access-groups/sync-template | vault:admin |
| Template | POST | /v1/access-group-templates | vault:admin |
| Template | POST | /v1/access-group-templates/clone | vault:admin |
| Template | GET | /v1/access-group-templates | vault:read |
| Template | GET | /v1/access-group-templates/{id} | vault:read |
| Template | PATCH | /v1/access-group-templates/{id}/memberships/{id} | vault:admin |
| Template | DELETE | /v1/access-group-templates/{id} | vault:admin |
| Trusted Sender | POST | /v1/vaults/{id}/trusted-senders | vault:admin |
| Trusted Sender | GET | /v1/vaults/{id}/trusted-senders | vault:read |
| Trusted Sender | DELETE | /v1/vaults/{id}/trusted-senders/{id} | vault:admin |
| Named Grant | POST | /v1/artifacts/{id}/grants | vault:admin |
| Named Grant | DELETE | /v1/artifacts/{id}/grants/{grant_id} | vault:admin |
| Parse Request | POST | /v1/artifacts/{id}/parse-requests | vault:admin |
| Parse Request | GET | /v1/artifacts/{id}/parse-requests | vault:read |
| Audit Log | GET | /v1/vaults/{id}/audit-log | vault:admin |
| Platform | GET | /v1/vaults | platform:read — Management Portal ONLY |
| Platform | GET | /v1/vaults/metrics | platform:read — Management Portal ONLY |
| Platform | GET | /v1/users | platform:read — Management Portal ONLY |

---

## 19. GateKeeper Integration Contract

VaultCore validates every inbound request against a JWT issued by GateKeeper. GateKeeper is a hard
runtime dependency — no fallback, no fail-open path. GateKeeper is currently COMPLETE and OPERATIONAL
(2 Fargate tasks, us-east-1, ECS cluster oneestateos-core, task definition oneestateos-gatekeeper:4).
This gate is satisfied.

> ⛔ **CRITICAL** VaultCore returns HTTP 503 if the GateKeeper JWKS endpoint is unreachable. Do not
> implement a cached-public-key fallback. Fail-open would undermine the back-channel VSUT revocation
> guarantee. The hard dependency is intentional and accepted.

### 19.1 Complete JWT Validation Flow

| Step | Check | On Failure |
|---|---|---|
| 1 | Extract Authorization: Bearer {token} header. | HTTP 401 MISSING_TOKEN |
| 2 | Fetch GateKeeper JWKS from GATEKEEPER_JWKS_URL. Cache 15-minute TTL in Redis. | HTTP 503 — hard dependency, no fallback |
| 3 | Validate JWT RS256 signature using GateKeeper public key from JWKS. | HTTP 401 INVALID_TOKEN |
| 4 | Validate claims: exp (not expired), iss (GateKeeper issuer URL), aud ("vaultcore"). | HTTP 401 INVALID_TOKEN |
| 5 | Extract scope claim. Validate scope covers the required scope for this endpoint. | HTTP 403 INSUFFICIENT_SCOPE |
| 6 | Extract sub claim → pseudonymous audit_actor_id. Extract app_id claim. Extract subscription_id claim (context token). All used in audit logging and Gate 2. | — |
| 7 | Validate app_id is ACTIVE in GateKeeper Trusted App Registry (platform gate). | HTTP 401 APP_NOT_REGISTERED or APP_SUSPENDED |
| 8 (Gate 2) | For all vault-scoped endpoints except POST /v1/vaults: validate subscription_id present in vc.vault_subscriptions for this vault_id with status = ACTIVE. | HTTP 403 SUBSCRIPTION_NOT_AUTHORIZED |

> ⛔ **CRITICAL** VaultCore NEVER stores real user_ids. The JWT sub claim is a pseudonymous
> audit_actor_id issued by GateKeeper. The owner_user_id field on vc.vault is set from this
> pseudonymous sub claim at vault creation — not from any raw user identity.

### 19.2 GateKeeper JWT Claims VaultCore Reads

| Claim | Type | VaultCore Usage |
|---|---|---|
| sub | UUID | Pseudonymous audit_actor_id. Used as owner_user_id at vault creation. Written to audit_actor_id on all audit log entries. |
| scope | TEXT | Space-separated OAuth scopes. Validated against required scope for each endpoint. |
| iss | TEXT | GateKeeper issuer URL. Validated: https://gatekeeper.oneestateos.com |
| aud | TEXT | Audience. Validated: "vaultcore" |
| exp | Unix timestamp | Token expiry. Validated. |
| app_id | UUID | Trusted app identifier. Validated against GateKeeper Trusted App Registry (Gate 1 step 7). |
| subscription_id | UUID/TEXT | Active subscription in the user's current context. Validated against vc.vault_subscriptions (Gate 2 step 8). |
| vault_id | UUID (VSUT only) | The vault this VSUT token is scoped to. Validated against target vault in request. |
| context_token | TEXT (VSUT only) | Ingress context stamped on artifact. REQUIRED in all VSUT tokens. |
| allowed_operation | TEXT (VSUT only) | Must equal "UPLOAD" for VaultCore VSUT uploads. |
| jti | UUID (VSUT only) | Unique token identifier. Redis revocation key: gatekeeper:revoked:vsut:{jti}. |

### 19.3 Environment Variables

| Variable | Value | Notes |
|---|---|---|
| GATEKEEPER_JWKS_URL | https://gatekeeper.oneestateos.com/v1/.well-known/jwks.json | Fetched on startup and cached 15 minutes in Redis. |
| GATEKEEPER_ISSUER | https://gatekeeper.oneestateos.com | Used for iss claim validation. |
| GATEKEEPER_AUDIENCE | vaultcore | Used for aud claim validation. |
| MANIFEST_JWKS_URL | https://manifest.oneestateos.com/v1/.wellknown/jwks.json | Fetched and cached 15 minutes in Redis. Used to verify Manifest RS256 signature on subscription registration requests. |

---

## 20. Implementation Build Order (Workstream A)

Five sequential phases. Phase A and B gates are the only hard sequencing constraints affecting other
workstreams. All phases assume GateKeeper is operational and Event Bus envelope schema v1 is locked —
both satisfied.

| Phase | Weeks | Deliverables |
|---|---|---|
| A | 1–2 | Vault identity: vc.vault (with owner_user_id), vc.vault_status_history, vc.vault_subscriptions. Vault creation API with atomic subscription registration. Gate 2 subscription validation in JWT flow. Slug generation logic (VaultCore owns uniqueness, RFC 5321 compliance). OPERATIONAL/SEALED state machine. Subscription management API (POST, PATCH, GET). Manifest JWKS verification for subscription registration. VaultCreated and SubscriptionAuthorized events. **Event Bus envelope schema v1 published to GitHub — HARD GATE for Parse Engine Workstream B.** |
| B | 3–4 | Artifact ingress + S3: all six ingress channels. Ingress security gate (synchronous, blocking, ClamAV). vc.ingress_alias registry + API. SMTP routing resolution algorithm (§5.3). INACTIVE alias → quarantine routing. VSUT validation (§6.4). vc.artifact with quarantine_reason field. S3 quarantine and safe zone prefixes. vc.trusted_sender_whitelist. ArtifactReceived and ArtifactQuarantined events. |
| C | 5–6 | Quarantine zone: all five disposition actions. vc.quarantine_event. ArtifactApprovedFromQuarantine, ArtifactRejectedFromQuarantine, ArtifactReQuarantined events. AWS SES email ingress integration. Parse request handling: vc.parse_request, ParseRequested event. |
| D | 7–8 | Storage + partitions + access control: vc.artifact_storage_event (append-only, transactional). vc.vault_partition. Partition CRUD. vc.access_group, vc.access_group_membership. Template tables (vc.access_group_template, vc.access_group_template_group, vc.access_group_template_membership). Template API including clone. Two-tier template hierarchy. Effective group materialisation and Redis caching. vc.named_user_grant. Tag-based artifact filtering on list endpoint (AND logic). **HARD GATE — Consumer Apps (Workstream C) can begin meaningfully after this milestone.** |
| E | 9–12 | Egress + audit trail + platform:read + hardening: pre-signed URL egress. Batch download. Email share. Cross-vault copy. vc.egress_event (write-before-execute). All 34 audit event types wired. vc.vault_audit_log. Audit log query + export. platform:read endpoints (vault list, metrics, user registry). Idempotency keys. Rate limiting. OpenAPI docs. Load testing. |

> ⛔ **CRITICAL** Phase A Week 2 hard gate: Event Bus envelope schema v1 published to GitHub. Parse
> Engine (Workstream B) cannot wire its subscriber until this is available. Missing this gate delays
> the entire Parse Engine critical path.

> ⛔ **CRITICAL** Phase D Week 8 hard gate: vault identity, ingress, access control, and audit trail
> stable. Consumer Apps (Workstream C) cannot begin meaningfully until this milestone.

---

## 21. Open Engineering Questions

| # | Question | Status | Resolution |
|---|---|---|---|
| OQ-1 | Consumer onboarding mechanism for vault_type registration | CLOSED | vault_type removed from VaultCore. owner_user_id + anchor_id is the vault identity. No type registration required. |
| OQ-2 | VSUT token issuance — VaultCore or GateKeeper? | CLOSED | GateKeeper is the VSUT issuer. VaultCore validates stateless via RS256. See §6.4. |
| OQ-3 | Portfolio node model ownership | CLOSED | Portfolio removed from VaultCore entirely. Portfolio membership stored in consumer Supabase only. VaultCore has no portfolio concept. |
| OQ-4 | Vault restoration from SEALED — runbook | OPEN — PRE-LAUNCH GATE | SEALED is irreversible via API. A restoration runbook must be documented BEFORE the first production vault is sealed. VaultCore implementation proceeds. SEALED must not be exercised in production without this runbook. |
| OQ-5 | Event Bus consumer authentication | CLOSED | Phase 1: Redis ACL per consumer group, credentials in Secrets Manager, 90-day rotation. Phase 2: IAM role-based on Kafka/MSK. See Event Bus Infrastructure Spec v1.0 §6 and §7. |
| OQ-6 | GDPR pseudonymisation model | CLOSED | VaultCore stores no real user_ids. Erasure is GateKeeper-only (audit_identity_map deletion). VaultCore audit trail never modified. |
| OQ-7 | Orphaned vault — all subscriptions REVOKED | OPEN | If all subscriptions on a vault are REVOKED, the vault becomes operationally inaccessible (Gate 2 blocks all requests). Vault data remains permanently intact. Resolution path (admin recovery, data export, archival) must be defined before launch. Does not block implementation. |

---

*One Estate, Inc. · VaultCore Infrastructure Specification · Baseline v1.0 · June 19, 2026 · Confidential*
*Architecture Owner: Mukesh Goswami · Platform Infrastructure Team · OneEstateOS-Production (389009238348)*
