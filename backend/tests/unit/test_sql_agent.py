import pytest
from investigator.agents.sql_agent import validate_sql, SqlRejected, run_sql
from investigator.graph import planner

GOOD = ["select company, period, value from analytics.sales_figures where level='company_total' order by value desc limit 5",
        "select report_year, count(*) from recall_campaigns where makes @> ARRAY['FORD'] group by 1",
        "with t as (select * from recall_campaigns) select count(*) from t join recall_vehicles v on v.campno = t.campno"]
BAD = ["delete from analytics.documents", "select * from sources", "select * from public.sources", "select * from pg_catalog.pg_user",
       "select 1; select 2", "select pg_sleep(10)", "select * from analytics.documents into outfile", "drop table x",
       "select set_config('x','y',false)", "select * from conversations", "select current_setting('server_version')", "update documents set file='x'",
       "select * from analytics.documents d, auth.users u"]


@pytest.mark.parametrize("q", GOOD)
def test_valid_queries_pass(q):
    assert validate_sql(q)


@pytest.mark.parametrize("q", BAD)
def test_dangerous_queries_rejected(q):
    with pytest.raises(SqlRejected):
        validate_sql(q)


def test_planner_routes_analytic_questions_to_sql_and_keeps_starters():
    assert planner.plan("Which 5 Ford models appear in the most recall campaigns since 2020?").route == "sql"
    assert planner.plan("Compare average vehicles affected per Ford recall campaign by year").route == "sql"
    assert planner.plan("Why did Ford sell fewer vehicles in the U.S. in Q3 2025?").route == "delivery_hold"
    assert planner.plan("When were the most Ford vehicles recalled?").route == "recall_timeline"
    assert planner.plan("How do I bake a cake?").route == "unsupported"
