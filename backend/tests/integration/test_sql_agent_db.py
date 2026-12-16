import pytest
from investigator.agents.sql_agent import run_sql, SqlRejected
from investigator.db import connection as db

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")


@pytest.fixture(scope="module")
def conn():
    with db.connect() as c:
        yield c


def test_run_sql_reads_the_curated_views_only(conn):
    cols, rows = run_sql(conn, "select count(*) as n from documents")
    assert rows[0][0] > 40
    assert run_sql(conn, "select file from documents where file like 'chat-%'")[1] == []       # chat-private documents are never exposed
    with pytest.raises(SqlRejected):
        run_sql(conn, "select * from public.sources")
    assert conn.execute("show transaction_read_only").fetchone()[0] == "off"                   # the connection is restored afterwards


def test_write_attempts_fail_even_if_validation_were_bypassed(conn):
    import psycopg
    conn.rollback(); conn.read_only = True
    try:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("create table analytics.x (a int)")
    finally:
        conn.rollback(); conn.read_only = False
