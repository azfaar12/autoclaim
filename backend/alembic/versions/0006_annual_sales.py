"""Annual U.S. sales by powertrain from 10-K / annual-report tables (Ford 'U.S. Sales by Type')

Revision ID: 0006
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    create table if not exists annual_sales (
      id bigserial primary key,
      source_version_id uuid not null references source_versions(id) on delete cascade,
      company_id text not null references companies(id),
      year int not null,
      basis text not null check (basis in ('us_sales','us_wholesales')),
      powertrain text not null check (powertrain in ('electric','hybrid','internal_combustion','total')),
      value numeric not null,
      locator text not null,                   -- p{n}
      line text not null,                      -- the exact printed line the number was read from
      unique (source_version_id, year, basis, powertrain)
    );
    create index if not exists annual_sales_lookup on annual_sales (company_id, year);
    alter table annual_sales enable row level security;      -- backend-only, like agent_cache
    """)


def downgrade() -> None:
    op.execute("drop table if exists annual_sales")
