# Open Engineering Questions

Tracked from spec §21. Update status/resolution here as they close — then mirror the resolution back
into the spec doc itself (spec is authoritative; this file just tracks what's still open).

| # | Question | Status | Notes |
|---|---|---|---|
| OQ-4 | Vault restoration from SEALED — runbook | **OPEN — PRE-LAUNCH GATE** | `SEALED` is irreversible via API. A restoration runbook must exist before the first production vault is sealed. Implementation may proceed; do not exercise SEALED in production without this runbook. |
| OQ-7 | Orphaned vault — all subscriptions REVOKED | **OPEN** | Vault becomes operationally inaccessible (Gate 2 blocks all requests) but data stays intact forever. Resolution path (admin recovery, export, archival) must be defined before launch. Does not block implementation. |

Closed items (OQ-1, OQ-2, OQ-3, OQ-5, OQ-6) are resolved directly in the spec body — see §21 for the
historical record if needed.
