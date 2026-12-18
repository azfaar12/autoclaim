"""Expose source_column (q_cur, q_prev, ytd_cur, ytd_prev) in the sales_figures view

Revision ID: 0009
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    create or replace view analytics.sales_figures as
      select o.company_id as company, o.period, o.period_type, o.basis, o.level, o.label, o.brand, o.value, o.status, o.published_pct,
             s.file as source_file, s.publication_date, o.evidence_id, o.source_column
      from public.sales_observations o
      join public.source_versions sv on sv.id = o.source_version_id and sv.is_current
      join public.sources s on s.id = sv.source_id and s.scope_conversation_id is null;
    """)


def downgrade() -> None:
    pass        # additive column on a view; leaving it is harmless
