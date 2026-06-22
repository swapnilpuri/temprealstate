"""Alembic environment. Creates the `vc` schema on first run if missing (spec §2.1 — schema is
created by migrations, never pre-created manually) and scopes autogenerate to that schema only.

Runs migrations on a SYNC engine (psycopg), not the app's runtime asyncpg driver. The CLI is
inherently single-shot/synchronous already — there's no async work to do here — and using the
async engine hit a reproducible driver bug on this environment (Python 3.14 + asyncpg/greenlet):
a single `op.execute(...)` DDL statement was being sent twice within one transaction, so the
second send failed with "already exists" and rolled back the whole migration. Confirmed via a
raw psycopg script that the same DDL is fine outside the async bridging path. See
docs/SPEC_DRIFT_LOG.md before reverting this to async."""

from logging.config import fileConfig

from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Connection

from alembic import context
from app.core.config import settings
from app.db.base import Base
from app.db import models  # noqa: F401  — ensures all models are registered on Base.metadata

config = context.config
sync_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql+psycopg://")
config.set_main_option("sqlalchemy.url", sync_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
SCHEMA = "vc"


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == SCHEMA
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=sync_url,
        target_metadata=target_metadata,
        literal_binds=True,
        include_name=include_name,
        version_table_schema=SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_name=include_name,
        version_table_schema=SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(sync_url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        do_run_migrations(connection)
        # The CREATE SCHEMA IF NOT EXISTS statement above auto-begins a transaction (SQLAlchemy
        # 2.0 "autobegin"); alembic's own begin_transaction() then nests inside it rather than
        # committing it. Without this explicit commit, exiting the `with` block above rolls the
        # whole migration back silently — no error, nothing persisted. Caught by checking the
        # actual schema after a "successful" run with no exception raised.
        connection.commit()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
