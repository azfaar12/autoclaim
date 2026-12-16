"""EconCompare base schema (conversations, messages, indicators, usage counters, RPCs)

Revision ID: 0001
"""
from pathlib import Path
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None
SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0001_econ_base.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    raise RuntimeError("Refusing to drop the base schema: it holds user conversations and World Bank data.")
