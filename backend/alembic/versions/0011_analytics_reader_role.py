"""A role that can read only the analytics views, used by the SQL agent

The SQL agent runs model-written SELECTs. Application code validates them, and the query now also runs as this role, so a validator gap
can still only reach the five curated views and never the chat, user or private-document tables.

Revision ID: 0011
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    do $$ begin
      if not exists (select 1 from pg_roles where rolname = 'analytics_reader') then
        create role analytics_reader nologin noinherit;
      end if;
    end $$;
    grant analytics_reader to current_user;
    revoke all on schema public from analytics_reader;
    grant usage on schema analytics to analytics_reader;
    grant select on all tables in schema analytics to analytics_reader;
    alter default privileges in schema analytics grant select on tables to analytics_reader;
    """)


def downgrade() -> None:
    op.execute("""
    revoke all on all tables in schema analytics from analytics_reader;
    revoke usage on schema analytics from analytics_reader;
    alter default privileges in schema analytics revoke select on tables from analytics_reader;
    """)
