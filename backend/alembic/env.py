"""Alembic environment. Raw-SQL revisions (no ORM models); URL comes from DATABASE_URL."""
from logging.config import fileConfig
from alembic import context
from sqlalchemy import create_engine, pool

from investigator.core import config as app_config

cfg = context.config
if cfg.config_file_name:
    fileConfig(cfg.config_file_name, disable_existing_loggers=False)


def _url() -> str:
    u = app_config.database_url()
    if not u:
        raise RuntimeError("DATABASE_URL is not set")
    for prefix in ("postgresql://", "postgres://"):
        if u.startswith(prefix):
            return "postgresql+psycopg://" + u[len(prefix):]
    return u


def run_migrations_offline() -> None:
    context.configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
