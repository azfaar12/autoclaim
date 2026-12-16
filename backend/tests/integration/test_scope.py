"""Chat-private documents: visible only inside their own chat, never in the shared corpus views."""
import pytest
from investigator.db import connection as db
from investigator.tools.toolbox import Toolbox

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")


@pytest.fixture()
def two_chats():
    with db.connect() as c:
        uid = c.execute("select id from auth.users limit 1").fetchone()[0]
        ids = [c.execute("insert into conversations (owner_id,title,kind) values (%s,'scope-test','investigator') returning id", (uid,)).fetchone()[0] for _ in range(2)]
        c.execute("""insert into sources (file, company, source_type, doc_type, publication_date, publication_provenance, scope_conversation_id)
                     values ('scope-test-private.pdf','ford','uploaded_filing','uploaded_filing','2024-01-01','user_supplied',%s)""", (ids[0],))
        sid = c.execute("select id from sources where file='scope-test-private.pdf'").fetchone()[0]
        svid = c.execute("insert into source_versions (source_id, ref, content_hash, parser_version, bytes, pages, local_key) values (%s,'scope-test-private.pdf@abc123def456','x','t',1,1,'k') returning id", (sid,)).fetchone()[0]
        c.execute("insert into passages (source_version_id, locator, page, kind, text) values (%s,'p1',1,'paragraph','zebrafish unique scope marker text')", (svid,))
        c.commit()
    yield [str(i) for i in ids]
    with db.connect() as c:
        c.execute("delete from conversations where id = any(%s)", (ids,)); c.execute("delete from sources where file='scope-test-private.pdf'"); c.commit()


def test_private_document_visible_only_in_its_chat(two_chats):
    mine, other = two_chats
    with db.connect() as c:
        files = lambda rows: {r["file"] for r in rows}
        assert "scope-test-private.pdf" in files(Toolbox(c, None, mine).search_chat_documents("zebrafish scope marker"))
        assert not Toolbox(c, None, other).search_chat_documents("zebrafish scope marker")
        assert not Toolbox(c).search_chat_documents("zebrafish scope marker")                    # no chat = no private documents
        for tb in (Toolbox(c, None, other), Toolbox(c)):                                          # and the shared-corpus search never returns it
            assert "scope-test-private.pdf" not in files(tb.search_filings("ford", "zebrafish unique scope marker"))
            assert "scope-test-private.pdf" not in files(tb._q("select s.file from sources s where " + tb._cut("s")[0], tb._cut("s")[1]))


def test_deleting_the_chat_removes_its_document(two_chats):
    with db.connect() as c:
        c.execute("delete from conversations where id=%s", (two_chats[0],)); c.commit()
        assert c.execute("select count(*) from sources where file='scope-test-private.pdf'").fetchone()[0] == 0
