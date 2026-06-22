"""Load test scenarios for VaultCore (spec §20 Phase E deliverable — "Load testing").

This is a deliverable artifact, not a result — running it requires a real deployed stack
(Postgres, Redis, S3, ClamAV, and a GateKeeper issuing real JWTs), none of which exist in this
dev/CI sandbox. See docs/SPEC_DRIFT_LOG.md for what's needed before this can actually be run.

Usage once that infra exists:
    pip install locust
    locust -f loadtest/locustfile.py --host https://api.example.com

Requires environment variables VAULTCORE_BEARER_TOKEN (a valid GateKeeper JWT with
vault:create/vault:write/vault:read/vault:admin scopes and an authorized subscription_id) and
VAULTCORE_VAULT_ID (an existing vault to load-test ingress/read against).
"""

import os
import uuid

from locust import HttpUser, between, task

BEARER_TOKEN = os.environ.get("VAULTCORE_BEARER_TOKEN", "")
VAULT_ID = os.environ.get("VAULTCORE_VAULT_ID", "")


class VaultCoreUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self):
        self.client.headers.update({"Authorization": f"Bearer {BEARER_TOKEN}"})

    @task(3)
    def get_vault(self):
        self.client.get(f"/v1/vaults/{VAULT_ID}")

    @task(5)
    def list_artifacts(self):
        self.client.get(f"/v1/vaults/{VAULT_ID}/artifacts")

    @task(2)
    def ingest_small_artifact(self):
        files = {"file": ("loadtest.txt", b"loadtest payload", "text/plain")}
        self.client.post(
            f"/v1/vaults/{VAULT_ID}/artifacts",
            files=files,
            data={"ingress_channel": "API", "context_token": "loadtest"},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )

    @task(1)
    def get_audit_log(self):
        self.client.get(f"/v1/vaults/{VAULT_ID}/audit-log?limit=50")

    @task(1)
    def get_telemetry(self):
        self.client.get(f"/v1/vaults/{VAULT_ID}/telemetry")
