"""Investigator conversations/runs: conversations.kind, messages.payload, investigation_runs, run_events, answer_snapshots

Revision ID: 0003
"""
from pathlib import Path
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None
SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0003_investigator_runs.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    for t in ("answer_snapshots", "run_events", "investigation_runs"):
        op.execute(f"drop table if exists {t} cascade")
    op.execute("alter table messages drop column if exists payload_version")
    op.execute("alter table messages drop column if exists payload")
    op.execute("alter table conversations drop column if exists kind")
