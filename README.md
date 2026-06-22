# VaultCore

Domain-blind, secure artifact vault engine — Layer 1A of OneEstateOS. Part of the Technology Core
Bundle (GateKeeper + VaultCore + Parse Engine).

**Start here:** [CLAUDE.md](CLAUDE.md) — non-negotiable principles, architecture summary, build order.

**Authoritative spec:** [docs/spec/VaultCore_Infrastructure_Spec_Baseline_v1_0.md](docs/spec/VaultCore_Infrastructure_Spec_Baseline_v1_0.md)

## Project layout

```
CLAUDE.md                   Claude Code project instructions (read this first)
docs/
  spec/                      Authoritative spec, transcribed from Baseline v1.0
  OPEN_QUESTIONS.md           OQ-4 / OQ-7 pre-launch gates, tracked from spec §21
  SPEC_DRIFT_LOG.md           Log of implementation decisions not originally in the spec
.claude/skills/
  vc-implement-phase/         Pick up the next Build Order phase (spec §20)
  vc-spec-check/               Conformance review of a diff against the spec
app/                          FastAPI service (vc schema, see spec §2)
alembic/                      DB migrations — owns vc.* tables only, no cross-schema FKs
tests/
```

## Implementation status

All five Build Order phases (A–E, spec §20) are implemented. Use the `vc-spec-check` skill to
review any new diff against the spec before considering follow-up work done.

## Local setup

```bash
cp .env.example .env   # fill in local Postgres/Redis values

# start Postgres + Redis
docker-compose up -d

# install the project + dev deps (uv creates/uses .venv automatically)
uv pip install -e ".[dev]"

# run migrations and start the API
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

The API requires a reachable `GATEKEEPER_JWKS_URL` to validate JWTs — there is no cached-key
fallback (spec §19.3), so auth-gated endpoints will return 503 if GateKeeper is unreachable.

## Stack

FastAPI + SQLAlchemy 2.0 (async) + Alembic, Postgres (`vaultcore_db`, schema `vc`, on the shared
`oneestateos-core-db` RDS instance — see spec §2), Redis (JWKS cache, Event Bus Phase 1, access-group
cache, VSUT revocation), S3 (quarantine + safe zones), GateKeeper for auth (RS256 JWT via JWKS).
