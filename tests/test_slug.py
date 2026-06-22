"""Unit tests for slug generation logic (spec §3.2).

Pure functions — no DB, no Redis, no I/O.
"""

import uuid

import pytest

from app.services.slug import (
    SLUG_BASE_MAX,
    SLUG_MAX_LEN,
    InvalidSlugError,
    derive_slug_candidate,
    generate_base_slug,
    validate_slug_format,
)

ANCHOR = uuid.UUID("12345678-0000-0000-0000-000000000000")


# ---------------------------------------------------------------------------
# validate_slug_format
# ---------------------------------------------------------------------------

class TestValidateSlugFormat:
    def test_valid_simple(self):
        validate_slug_format("hello-world")  # no exception

    def test_valid_alphanumeric(self):
        validate_slug_format("abc123")

    def test_valid_min_length(self):
        validate_slug_format("abc")

    def test_valid_max_length(self):
        validate_slug_format("a" * SLUG_MAX_LEN)

    def test_rejects_uppercase(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("Hello")

    def test_rejects_underscore(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("hello_world")

    def test_rejects_space(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("hello world")

    def test_rejects_leading_hyphen(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("-hello")

    def test_rejects_trailing_hyphen(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("hello-")

    def test_rejects_too_short(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("ab")

    def test_rejects_too_long(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("a" * (SLUG_MAX_LEN + 1))

    def test_rejects_empty(self):
        with pytest.raises(InvalidSlugError):
            validate_slug_format("")


# ---------------------------------------------------------------------------
# generate_base_slug
# ---------------------------------------------------------------------------

class TestGenerateBaseSlug:
    def test_returns_suggestion_when_valid(self):
        slug = generate_base_slug(ANCHOR, "my-vault-slug")
        assert slug == "my-vault-slug"

    def test_raises_on_invalid_suggestion(self):
        with pytest.raises(InvalidSlugError):
            generate_base_slug(ANCHOR, "Invalid_SLUG!")

    def test_generates_from_anchor_when_no_suggestion(self):
        slug = generate_base_slug(ANCHOR, None)
        # First 8 hex chars of ANCHOR (no hyphens) = "12345678"
        assert slug.startswith("12345678-")
        assert len(slug) == 13  # 8 + hyphen + 4-char suffix

    def test_generated_slug_valid_format(self):
        slug = generate_base_slug(ANCHOR, None)
        validate_slug_format(slug)  # must not raise

    def test_generated_slug_within_length(self):
        for _ in range(20):
            slug = generate_base_slug(ANCHOR, None)
            assert len(slug) <= SLUG_MAX_LEN


# ---------------------------------------------------------------------------
# derive_slug_candidate (suffix logic)
# ---------------------------------------------------------------------------

class TestDeriveSlugCandidate:
    def test_attempt_0_returns_base(self):
        assert derive_slug_candidate("hello", 0) == "hello"

    def test_attempt_1_appends_dash_2(self):
        assert derive_slug_candidate("hello", 1) == "hello-2"

    def test_attempt_2_appends_dash_3(self):
        assert derive_slug_candidate("hello", 2) == "hello-3"

    def test_base_truncated_to_61_before_suffix(self):
        # Base that is exactly 64 chars — must be truncated to 61 before "-2" is appended
        long_base = "a" * SLUG_MAX_LEN
        candidate = derive_slug_candidate(long_base, 1)
        assert len(candidate) <= SLUG_MAX_LEN
        assert candidate.endswith("-2")

    def test_base_exactly_61_chars_fits_suffix(self):
        base = "a" * SLUG_BASE_MAX  # 61 chars
        candidate = derive_slug_candidate(base, 1)
        assert candidate == "a" * SLUG_BASE_MAX + "-2"
        assert len(candidate) == SLUG_BASE_MAX + 2  # 63 chars ≤ 64

    def test_attempt_99_appends_dash_100(self):
        assert derive_slug_candidate("hello", 99) == "hello-100"

    def test_no_double_hyphen_when_base_ends_with_hyphen_after_truncation(self):
        # Base of 61 chars ending with hyphen (after truncation) should not produce "--2"
        base = "a" * 60 + "-" + "b" * 3  # 64 chars; truncated to 61 = "aaa...a-" + stripped → "aaa...a"
        candidate = derive_slug_candidate(base, 1)
        assert "--" not in candidate
