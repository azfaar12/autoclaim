"""Investigator public-source tables (sources, passages, sales, filings, campaigns, notices, gaps) + RLS

Revision ID: 0002
"""
from pathlib import Path
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None
SQL = Path(__file__).resolve().parents[1] / "sql"
TABLES = ["coverage_gaps", "notice_campaign_links", "dealer_notices", "campaign_vehicle_rows", "campaigns", "financial_facts", "filings",
          "sales_observations", "model_aliases", "model_families", "makes", "companies", "source_cells", "source_tables", "passages",
          "source_versions", "ingestion_runs", "sources"]


def upgrade() -> None:
    op.execute((SQL / "0002_investigator_sources.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"drop table if exists {t} cascade")
