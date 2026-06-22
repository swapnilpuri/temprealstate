"""Synchronous blocking security gate (spec §6.2, Principle 04).

CRITICAL: This gate executes synchronously for every artifact on every channel.
An artifact is NEVER written to storage if the gate rejects it. No deferred path.
This is Principle 04 — absolute, no exceptions.
"""

import hashlib
from dataclasses import dataclass

from fastapi import HTTPException

_MAX_SIZE = 2 * 1024 * 1024 * 1024  # 2 GB — spec §6.2 hard ceiling, non-negotiable

# Blocked MIME types — executables and scripts (spec §6.2 open-format blocked-list policy)
_BLOCKED_MIME_TYPES = frozenset({
    "application/x-dosexec",
    "application/x-executable",
    "application/x-mach-binary",
    "application/x-sharedlib",
    "application/x-msdownload",
    "application/x-sh",
    "application/x-csh",
    "text/x-shellscript",
    "application/x-python-code",
    "application/x-bat",
    "application/x-msdos-program",
    "text/x-powershell",
})


@dataclass
class GatePassResult:
    mime_type: str
    sha256_hash: str


def _detect_mime(data: bytes) -> str:
    """Magic byte MIME detection — NOT filename extension (spec §6.2)."""
    import filetype
    kind = filetype.guess(data)
    return kind.mime if kind is not None else "application/octet-stream"


async def run_security_gate(
    data: bytes,
    vault_status: str,
    expected_sha256: str | None,
    clamav_scanner: "ClamAVScanner",
) -> GatePassResult:
    """Run all ingress security gate checks (spec §6.2). Raises HTTPException on any failure.

    Gate checks (all synchronous and blocking):
      1. Hard size ceiling: 2 GB → HTTP 413 ARTIFACT_TOO_LARGE
      2. Vault status OPERATIONAL → HTTP 409 VAULT_SEALED
      3. ClamAV malware scan → HTTP 422 MALWARE_DETECTED
      4. MIME type magic byte blocked list → HTTP 422 BLOCKED_FILE_TYPE
      5. SHA-256 integrity check (if client provided expected hash) → HTTP 422 CORRUPT_ARTIFACT
    """
    if len(data) > _MAX_SIZE:
        raise HTTPException(
            413,
            {"error": {"code": "ARTIFACT_TOO_LARGE", "message": "Artifact exceeds 2 GB hard ceiling (spec §6.2)", "details": None}},
        )

    if vault_status == "SEALED":
        raise HTTPException(
            409,
            {"error": {"code": "VAULT_SEALED", "message": "Vault is sealed; artifact ingress not permitted (spec §6.2)", "details": None}},
        )

    threat = await clamav_scanner.scan_buffer(data)
    if threat is not None:
        raise HTTPException(
            422,
            {"error": {"code": "MALWARE_DETECTED", "message": f"Malware detected: {threat}", "details": None}},
        )

    mime_type = _detect_mime(data)
    if mime_type in _BLOCKED_MIME_TYPES:
        raise HTTPException(
            422,
            {"error": {"code": "BLOCKED_FILE_TYPE", "message": f"File type '{mime_type}' is not permitted (spec §6.2)", "details": None}},
        )

    computed_sha256 = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and expected_sha256.lower() != computed_sha256:
        raise HTTPException(
            422,
            {"error": {"code": "CORRUPT_ARTIFACT", "message": "SHA-256 hash mismatch — artifact may be corrupt (spec §6.2)", "details": None}},
        )

    return GatePassResult(mime_type=mime_type, sha256_hash=computed_sha256)


class ClamAVScanner:
    """ClamAV daemon client. Inject a mock in tests."""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port

    async def scan_buffer(self, data: bytes) -> str | None:
        """Returns None if clean, threat name string if malware detected."""
        import asyncio
        import io

        import clamd

        client = clamd.ClamdNetworkSocket(self._host, self._port)
        result = await asyncio.to_thread(client.instream, io.BytesIO(data))
        status, threat = list(result.values())[0]
        return threat if status == "FOUND" else None
