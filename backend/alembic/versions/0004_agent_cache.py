"""Cache of validated model-agent findings (keeps repeat questions off the rate-limited provider)

Revision ID: 0004
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    create table if not exists agent_cache (
      key text primary key,                      -- sha256(route|agent|question|cutoff|corpus_version|model)
      route text not null,
      agent text not null,
      corpus_version text not null,
      findings jsonb not null,                   -- validated claims + evidence snapshot
      created_at timestamptz not null default now()
    );
    create index if not exists agent_cache_created on agent_cache (created_at);
    alter table agent_cache enable row level security;   -- no policy: only the backend (owner connection) reads/writes
    """)


def downgrade() -> None:
    op.execute("drop table if exists agent_cache")
