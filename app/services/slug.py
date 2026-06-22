"""Slug generation — VaultCore owns uniqueness and RFC 5321 compliance (spec §3.2).

These are pure functions; all DB uniqueness checks happen in vault.py via the session.
"""

import random
import re
import string
import uuid

SLUG_MAX_LEN = 64  # RFC 5321 local-part ceiling (spec §3.2)
SLUG_MIN_LEN = 3
SLUG_BASE_MAX = 61  # truncate base here before appending -2 / -3 suffix (3 chars: hyphen + digit)
_VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$|^[a-z0-9]$")
_ALLOWED_CHARS_RE = re.compile(r"^[a-z0-9-]+$")
_RANDOM_CHARS = string.ascii_lowercase + string.digits


class InvalidSlugError(ValueError):
    """Slug suggestion has invalid format (spec §3.3 step 5 → HTTP 400 INVALID_SLUG_FORMAT)."""


def validate_slug_format(slug: str) -> None:
    """Raise InvalidSlugError if the candidate is not a valid slug.

    Rules (spec §3.2):
    - Characters: [a-z0-9-] only
    - Length: 3–64 inclusive
    - No leading or trailing hyphens
    """
    if not slug:
        raise InvalidSlugError("Slug must not be empty")
    if not _ALLOWED_CHARS_RE.match(slug):
        raise InvalidSlugError(f"Slug '{slug}' contains invalid characters; only [a-z0-9-] allowed")
    if len(slug) < SLUG_MIN_LEN:
        raise InvalidSlugError(f"Slug '{slug}' is shorter than the minimum {SLUG_MIN_LEN} characters")
    if len(slug) > SLUG_MAX_LEN:
        raise InvalidSlugError(f"Slug '{slug}' exceeds the {SLUG_MAX_LEN}-character RFC 5321 ceiling")
    if slug.startswith("-") or slug.endswith("-"):
        raise InvalidSlugError(f"Slug '{slug}' must not start or end with a hyphen")


def _random_suffix(length: int = 4) -> str:
    return "".join(random.choices(_RANDOM_CHARS, k=length))


def generate_base_slug(anchor_id: uuid.UUID, slug_suggestion: str | None) -> str:
    """Return a candidate base slug (without uniqueness resolution).

    - If suggestion provided: validate format and return it (truncated to SLUG_BASE_MAX if needed
      only when a suffix will be appended — caller handles truncation during uniqueness resolution).
    - If no suggestion: derive from first 8 hex chars of anchor_id + '-' + 4-char random suffix.
      This form is always ≤ 13 chars, well within the 64-char limit.

    Raises InvalidSlugError on bad suggestion format.
    """
    if slug_suggestion is not None:
        validate_slug_format(slug_suggestion)
        return slug_suggestion

    hex_prefix = anchor_id.hex[:8]  # first 8 hex chars of the UUID (no hyphens)
    return f"{hex_prefix}-{_random_suffix(4)}"


def derive_slug_candidate(base: str, attempt: int) -> str:
    """Return the slug candidate for the given uniqueness attempt (0 = base, 1 = base-2, etc.).

    When a suffix is needed, the base is truncated to SLUG_BASE_MAX (61 chars) before appending
    the '-N' suffix, keeping the total within the 64-char RFC 5321 ceiling (spec §3.2).
    """
    if attempt == 0:
        return base
    suffix = f"-{attempt + 1}"  # attempt=1 → "-2", attempt=2 → "-3" etc.
    truncated_base = base[:SLUG_BASE_MAX]
    # Strip any trailing hyphens left by truncation to avoid "--N" sequences.
    truncated_base = truncated_base.rstrip("-")
    candidate = truncated_base + suffix
    # Safety: if somehow still too long (shouldn't happen given SLUG_BASE_MAX), truncate.
    return candidate[:SLUG_MAX_LEN]
