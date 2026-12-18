"""Database-level protection: the corpus is backend-only, and the SQL agent's role can reach only the analytics views."""
import psycopg
import pytest
from investigator.agents import sql_agent
from investigator.db import connection as db

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")
CORPUS = ["sources", "source_versions", "passages", "source_tables", "source_cells", "sales_observations", "annual_sales", "filings", "financial_facts",
          "campaigns", "dealer_notices", "coverage_gaps", "agent_cache"]


def _denied(role: str, table: str) -> bool:
    with db.connect() as c:
        c.execute(f"set local role {role}")
        try:
            c.execute(f"select 1 from {table} limit 1")
            return False
        except psycopg.errors.InsufficientPrivilege:
            return True


@pytest.mark.parametrize("role", ["authenticated", "anon"])
def test_signed_in_users_and_guests_cannot_read_corpus_tables_through_the_api_roles(role):
    open_ = [t for t in CORPUS if not _denied(role, f"public.{t}")]
    assert open_ == [], f"{role} can still read {open_}"


def test_the_sql_agent_role_reaches_only_the_analytics_views():
    for table in ("public.sources", "public.passages", "public.conversations", "public.messages", "auth.users", "public.agent_cache"):
        assert _denied("analytics_reader", table), table
    with db.connect() as c:
        c.execute("set local role analytics_reader")
        assert c.execute("select count(*) from analytics.documents").fetchone()[0] >= 0


def test_run_sql_still_works_and_cannot_be_talked_into_other_tables():
    with db.connect() as c:
        cols, rows = sql_agent.run_sql(c, "select count(*) as n from analytics.documents")
        assert cols == ["n"] and rows[0][0] >= 0
        assert c.read_only is False
        with pytest.raises(sql_agent.SqlRejected):
            sql_agent.run_sql(c, "select * from public.sources")


@pytest.mark.parametrize("sql", ["select pg_read_file('/etc/passwd')", "select current_setting('server_version')", "select version()", "select set_config('a','b',false)",
                                 "select * from analytics.documents d join auth.users u on true", "select lo_import('x')"])
def test_dangerous_functions_and_tables_are_rejected_by_the_validator(sql):
    with pytest.raises(sql_agent.SqlRejected):
        sql_agent.validate_sql(sql)


def test_normal_analytics_queries_are_accepted():
    for sql in ["select company, period, sum(value) over () as total from analytics.sales_figures where source_column = 'q_cur' order by period limit 5",
                "select campno from analytics.recall_campaigns where makes @> ARRAY['FORD'] and report_year >= 2020 group by campno",
                "select round(100.0 * count(*) / nullif(sum(count(*)) over (), 0), 1) from analytics.recall_vehicles group by model"]:
        sql_agent.validate_sql(sql)
