"""Corpus tables are backend-only: the database API no longer lets signed-in users (or guests) read them

Revision 0002 gave every `authenticated` user SELECT on the corpus tables with a policy of `using (true)`. Revision 0007 then added
`sources.scope_conversation_id` (documents private to one chat) but the policy was never narrowed, so any signed-in user could read other
chats' private documents straight from the database API. Only the backend (owner connection) reads these tables, so access is revoked.

Revision ID: 0010
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TABLES = ["sources", "ingestion_runs", "source_versions", "passages", "source_tables", "source_cells", "companies", "makes", "model_families",
          "model_aliases", "sales_observations", "filings", "financial_facts", "campaigns", "campaign_vehicle_rows", "dealer_notices",
          "notice_campaign_links", "coverage_gaps", "annual_sales", "agent_cache"]


def upgrade() -> None:
    for t in TABLES:
        op.execute(f"""do $$ begin
          if to_regclass('public.{t}') is not null then
            execute 'revoke all on table public.{t} from anon, authenticated';
            execute 'drop policy if exists "read {t}" on public.{t}';
          end if;
        end $$;""")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"""do $$ begin
          if to_regclass('public.{t}') is not null then
            execute 'grant select on table public.{t} to authenticated';
          end if;
        end $$;""")
