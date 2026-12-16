"""Allow 'user_supplied' as a publication-date provenance (documents added from the UI with a date typed by the user)

Revision ID: 0005
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table sources drop constraint if exists sources_publication_provenance_check;
    alter table sources add constraint sources_publication_provenance_check
      check (publication_provenance in ('sec_submissions','document_text','pdf_metadata','user_supplied','unknown'));
    """)


def downgrade() -> None:
    op.execute("""
    update sources set publication_provenance='unknown' where publication_provenance='user_supplied';
    alter table sources drop constraint if exists sources_publication_provenance_check;
    alter table sources add constraint sources_publication_provenance_check
      check (publication_provenance in ('sec_submissions','document_text','pdf_metadata','unknown'));
    """)
