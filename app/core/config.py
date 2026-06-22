"""Environment-driven settings. See .env.example and spec §19.3 for the canonical variable list."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str
    event_bus_redis_url: str
    event_bus_schema_version: str = "1"

    artifact_bucket: str
    aws_region: str = "us-east-1"

    gatekeeper_jwks_url: str
    gatekeeper_issuer: str
    gatekeeper_audience: str = "vaultcore"
    manifest_jwks_url: str

    platform_email_domain: str = "vault.oneestateos.com"
    max_artifact_size_bytes: int = 2 * 1024 * 1024 * 1024  # 2 GB hard ceiling — spec §6.2, never raise

    # SES inbound — Phase C (spec §5.3, §20). SES "S3 action" stores the raw MIME message
    # keyed by mail.messageId under this prefix; the Lambda "Action" then invokes our handler.
    ses_inbox_bucket: str = ""
    ses_inbox_prefix: str = "inbound/"

    # SES outbound — Phase E email share (spec §12). Must be a verified SES identity.
    platform_share_email_sender: str = "vault-share@vault.oneestateos.com"

    # Idempotency-Key dedupe window (spec §18.1)
    idempotency_ttl_seconds: int = 24 * 60 * 60

    # Rate limiting — spec §20 names the deliverable but gives no numbers; see SPEC_DRIFT_LOG.md
    rate_limit_requests_per_window: int = 100
    rate_limit_window_seconds: int = 60

    clamd_host: str = "localhost"
    clamd_port: int = 3310


settings = Settings()  # type: ignore[call-arg]
