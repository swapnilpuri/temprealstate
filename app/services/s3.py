"""S3 artifact storage service.

Two-zone architecture per spec §6.3:
  quarantine zone — separate IAM policy, main VaultCore role cannot read
  safe zone        — standard VaultCore role

S3 key format: {vault_id}/{zone}/{artifact_id}/{original_filename}  (spec §7.1)
"""

import asyncio
import uuid

import boto3

from app.core.config import settings

ZONE_QUARANTINE = "quarantine"
ZONE_SAFE = "safe"


def _make_s3_key(vault_id: uuid.UUID, zone: str, artifact_id: uuid.UUID, filename: str) -> str:
    return f"{vault_id}/{zone}/{artifact_id}/{filename}"


class S3Service:
    """Thin async wrapper around boto3 S3 client. Inject a mock in tests."""

    def __init__(self) -> None:
        self._client = boto3.client("s3", region_name=settings.aws_region)
        self._bucket = settings.artifact_bucket

    async def upload(self, s3_key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=s3_key,
            Body=data,
            ContentType=content_type,
        )

    async def delete(self, s3_key: str) -> None:
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self._bucket,
            Key=s3_key,
        )

    async def generate_presigned_url(self, s3_key: str, ttl_seconds: int = 900) -> str:
        return await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self._bucket, "Key": s3_key},
            ExpiresIn=ttl_seconds,
        )

    async def move_object(self, source_key: str, dest_key: str, content_type: str) -> None:
        """Copy source_key to dest_key, then delete source_key.

        Used by quarantine disposition actions (spec §8.1) to move an object between the
        quarantine and safe zones. NOTE: per spec §8 the main VaultCore role cannot read the
        quarantine zone — in production this method must run under a disposition-specific IAM
        role with read access to both prefixes, distinct from the main ingress role used for
        `upload`/`delete`. See SPEC_DRIFT_LOG.md.
        """
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=self._bucket,
            CopySource={"Bucket": self._bucket, "Key": source_key},
            Key=dest_key,
            ContentType=content_type,
        )
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self._bucket,
            Key=source_key,
        )

    async def copy_object(self, source_key: str, dest_key: str, content_type: str) -> None:
        """Copy source_key to dest_key, leaving the source untouched. Used by cross-vault copy
        (spec §12 — "source unchanged")."""
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=self._bucket,
            CopySource={"Bucket": self._bucket, "Key": source_key},
            Key=dest_key,
            ContentType=content_type,
        )

    async def download(self, s3_key: str) -> bytes:
        """Fetch object bytes. Used by batch download (zip assembly)."""
        response = await asyncio.to_thread(
            self._client.get_object,
            Bucket=self._bucket,
            Key=s3_key,
        )
        return await asyncio.to_thread(response["Body"].read)

    def quarantine_key(self, vault_id: uuid.UUID, artifact_id: uuid.UUID, filename: str) -> str:
        return _make_s3_key(vault_id, ZONE_QUARANTINE, artifact_id, filename)

    def safe_key(self, vault_id: uuid.UUID, artifact_id: uuid.UUID, filename: str) -> str:
        return _make_s3_key(vault_id, ZONE_SAFE, artifact_id, filename)
