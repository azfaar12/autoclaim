"""Curated read-only views for the SQL agent (shared corpus only: chat-private documents are excluded)

Revision ID: 0008
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    create schema if not exists analytics;
    create or replace view analytics.sales_figures as
      select o.company_id as company, o.period, o.period_type, o.basis, o.level, o.label, o.brand, o.value, o.status, o.published_pct,
             s.file as source_file, s.publication_date, o.evidence_id
      from public.sales_observations o
      join public.source_versions sv on sv.id = o.source_version_id and sv.is_current
      join public.sources s on s.id = sv.source_id and s.scope_conversation_id is null;
    comment on view analytics.sales_figures is 'U.S. sales (Ford) and deliveries (GM) read from release tables. One row per figure. value is in vehicles.';
    create or replace view analytics.annual_us_sales as
      select a.company_id as company, a.year, a.basis, a.powertrain, a.value, s.file as source_file, s.publication_date
      from public.annual_sales a
      join public.source_versions sv on sv.id = a.source_version_id and sv.is_current
      join public.sources s on s.id = sv.source_id and s.scope_conversation_id is null;
    comment on view analytics.annual_us_sales is 'Full-year U.S. sales totals by powertrain from 10-K tables.';
    create or replace view analytics.recall_campaigns as
      select c.campno, c.make_texts as makes, c.mfgtxt as manufacturer, c.rcltype as recall_type, c.report_received,
             extract(year from c.report_received)::int as report_year,
             (select max(x) from unnest(c.potaff_values) x) as vehicles_potentially_affected,
             c.defect_summary, c.consequence_summary, c.corrective_action
      from public.campaigns c;
    comment on view analytics.recall_campaigns is 'NHTSA recall campaigns, one row per campaign. vehicles_potentially_affected is per campaign (never sum across campaigns of the same defect).';
    create or replace view analytics.recall_vehicles as
      select v.campno, v.maketxt as make, v.modeltxt as model, v.yeartxt as model_year, v.compname as component, v.potaff as vehicles_potentially_affected
      from public.campaign_vehicle_rows v;
    comment on view analytics.recall_vehicles is 'One row per make/model/model-year covered by a recall campaign. Join to recall_campaigns on campno.';
    create or replace view analytics.documents as
      select s.file, s.company, s.source_type, s.doc_type, s.reporting_period, s.publication_date
      from public.sources s where s.scope_conversation_id is null;
    comment on view analytics.documents is 'The documents in the shared corpus.';
    """)


def downgrade() -> None:
    op.execute("drop schema if exists analytics cascade;")
