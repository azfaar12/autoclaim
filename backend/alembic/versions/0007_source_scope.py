"""Sources can be scoped to one conversation (documents added from inside a chat are private to it)

Revision ID: 0007
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table sources add column if not exists scope_conversation_id uuid references conversations(id) on delete cascade;
    create index if not exists sources_scope on sources (scope_conversation_id) where scope_conversation_id is not null;
    """)


def downgrade() -> None:
    op.execute("drop index if exists sources_scope; alter table sources drop column if exists scope_conversation_id;")
