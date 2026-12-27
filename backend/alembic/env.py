"""Alembic environment.

Database URL resolution, in order:
1. ALEMBIC_DATABASE_URL env var (fresh-database tests, one-off runs).
2. app.config settings DATABASE_URL (server env / .env.local) —
   the same source the running backend uses, so migrations can
   never silently target a different database than the app.
"""

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _database_url() -> str:
    override = os.environ.get("ALEMBIC_DATABASE_URL", "").strip()
    if override:
        return override
    from app.config import settings

    url = settings.DATABASE_URL.strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not configured; set it in the server env "
            "or pass ALEMBIC_DATABASE_URL for a test database."
        )
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+psycopg://", 1)
    elif url.startswith("postgresql://") and "+psycopg" not in url:
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


from app.db.database import Base  # noqa: E402
from app.db import models  # noqa: E402,F401  (register all tables)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            # SQLite cannot ALTER most things in place; batch mode
            # keeps fresh-test-database migrations working there too.
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
