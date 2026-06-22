# One module per resource domain, mirroring spec sections:
#   vault_service.py        — §3 vault identity, slug generation, seal/restore state machine
#   subscription_service.py — §4 three-gate authorization, Manifest RS256 verification
#   ingress_service.py      — §5 alias routing, §6 ingress channels + synchronous security gate
#   quarantine_service.py   — §8 disposition actions
#   access_control_service.py — §10 effective group resolution, templates, named grants
#   storage_service.py      — §11 telemetry
#   egress_service.py       — §12 download/share/copy, write-before-execute egress_event
#   audit_service.py        — §14 append-only audit log, all 34 event types
#   parse_request_service.py — §15
