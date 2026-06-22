# Phase A: vault, vault_status_history, vault_subscriptions, vault_partition, vault_audit_log
#   (vault_partition + vault_audit_log are Phase D/E tables created early because the vault creation
#   transaction requires them atomically — see SPEC_DRIFT_LOG)
# Phase B: artifact, ingress_alias, trusted_sender_whitelist (spec §5, §6, §7, §16)
# Phase C: quarantine_event, parse_request (spec §8, §15)
# Phase D: access_group*, access_group_template*, named_user_grant, artifact_storage_event
# Phase E: egress_event (spec §12)
#
# Import each model module here so Alembic autogenerate can see it via app.db.base.Base.
from app.db.models import vault  # noqa: F401
from app.db.models import artifact  # noqa: F401
