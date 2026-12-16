"""SQL agent: the model writes one read-only SELECT over curated views; application code validates and runs it.

The model never sees credentials and never executes anything. Guard layers, all enforced here:
  1. sqlglot parses the text: exactly one SELECT, only analytics.* views, no risky functions;
  2. the connection is read-only with a statement timeout and the search_path is the analytics schema;
  3. results are capped; chat-private documents are excluded by the views themselves.
"""
from __future__ import annotations
import hashlib, re
from decimal import Decimal
from datetime import date, datetime
from typing import Any
import sqlglot
from sqlglot import exp
from pydantic import BaseModel, Field
from investigator.agents import factory as ag
from investigator.core import config, limits
from investigator.services import cache

MAX_ROWS = 100
ALLOWED = {"sales_figures", "annual_us_sales", "recall_campaigns", "recall_vehicles", "documents"}
ALLOWED_FUNCS = {"generate_series", "unnest", "to_char", "date_trunc", "regexp_replace", "initcap", "array_length", "cardinality", "extract", "round", "abs", "coalesce", "nullif", "greatest", "least", "lower", "upper", "position", "split_part"}
ROWS_TOKEN_CAP = 2500


class SqlOut(BaseModel):
    sql: str = Field(description="One PostgreSQL SELECT statement using only the listed views.")
    title: str = Field(description="Short title of the result table, plain language.")
    explanation: str = Field(description="One sentence saying what the query computes and how, with NO numbers.")


class SqlRejected(ValueError):
    pass


def validate_sql(sql: str) -> str:
    sql = sql.strip().rstrip(";").strip()
    if not sql or len(sql) > 4000:
        raise SqlRejected("empty or too long")
    try:
        trees = sqlglot.parse(sql, dialect="postgres")
    except sqlglot.errors.ParseError as e:
        raise SqlRejected(f"could not parse: {str(e)[:160]}")
    if len(trees) != 1 or trees[0] is None:
        raise SqlRejected("exactly one statement is allowed")
    t = trees[0]
    if not isinstance(t, (exp.Select, exp.Union, exp.Subquery)):
        raise SqlRejected("only SELECT statements are allowed")
    ctes = {c.alias_or_name.lower() for c in t.find_all(exp.CTE)}
    for n in t.walk():
        node = n[0] if isinstance(n, tuple) else n
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command, exp.Into, exp.Lock, exp.Set, exp.Copy)):
            raise SqlRejected("statement type not allowed")
        if isinstance(node, exp.Table):
            name = (node.name or "").lower()
            db = (node.db or "").lower()
            if name in ctes and not db:
                continue
            if isinstance(node.this, exp.Func) or name not in ALLOWED or db not in ("", "analytics") or node.catalog:
                raise SqlRejected(f"table or view not allowed: {node.sql()[:60]}")
        if isinstance(node, exp.Anonymous) and node.name.lower() not in ALLOWED_FUNCS:
            raise SqlRejected(f"function not allowed: {node.name}")
    return sql


def run_sql(conn, sql: str) -> tuple[list[str], list[tuple]]:
    sql = validate_sql(sql)
    conn.rollback()
    conn.read_only = True
    try:
        with conn.cursor() as cur:
            cur.execute("set local statement_timeout = '6s'")
            cur.execute("set local search_path = analytics")
            cur.execute(f"select * from ({sql}) as q limit {MAX_ROWS + 1}")
            cols = [d.name for d in cur.description]
            return cols, cur.fetchall()
    finally:
        conn.rollback()
        conn.read_only = False


def schema_text(conn) -> str:
    rows = conn.execute("""select c.relname, d.description, a.attname, format_type(a.atttypid, a.atttypmod)
        from pg_class c join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'analytics'
        left join pg_description d on d.objoid = c.oid and d.objsubid = 0
        join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
        where c.relkind = 'v' order by c.relname, a.attnum""").fetchall()
    out: dict[str, list] = {}
    for rel, desc, col, typ in rows:
        out.setdefault(rel, [desc, []])[1].append(f"{col} {typ}")
    return "\n".join(f"{r}({', '.join(cols)}) -- {d}" for r, (d, cols) in out.items())


HINTS = ("Notes: sales_figures.company is 'ford' or 'gm'; period is like '2025Q3' (period_type 'quarter') or 'YYYY-MM' / 'YYYYQn' for ytd columns; use basis 'us_sales' for Ford and 'us_deliveries' for GM; "
         "level 'company_total' is the all-vehicles row, 'model' rows are single models; status 'value' means a reported figure (do not filter on any other status word). Quarterly rows may exist for the same period under several source_column values "
         "(q_cur = the quarter, q_prev = the same quarter a year earlier, ytd_*): prefer source_column='q_cur' for the quarter itself. "
         "recall_campaigns.makes is an array of upper-case makes, e.g. makes @> ARRAY['FORD']. Never sum vehicles_potentially_affected across campaigns as if they were distinct vehicles; say 'campaign-level populations' if you total them. "
         "Return at most 50 rows with ORDER BY. Use only the listed views.")

PROMPT = (ag.UNTRUSTED_NOTE + "You write one PostgreSQL SELECT for an analyst of Ford and GM U.S. sales, NHTSA recalls and 10-K totals. "
          "Views (schema analytics):\n{schema}\n{hints}\nIf the data cannot answer the question, still return your best relevant SELECT (for example listing the periods that exist).")


def _jsonable(v: Any):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    if isinstance(v, list):
        return ", ".join(str(_jsonable(x)) for x in v)
    return v


def _generate(ctx, conn, question: str, error: str | None, previous: str | None) -> SqlOut:
    model = config.groq_model()
    if limits.is_exhausted(model) and config.groq_fallback_model():
        model = config.groq_fallback_model()
    user = question if not error else f"{question}\n\nYour previous query was:\n{previous}\nIt failed: {error}\nWrite a corrected query."
    system = PROMPT.format(schema=schema_text(conn), hints=HINTS)
    for m in [model] + ([config.groq_fallback_model()] if config.groq_fallback_model() and config.groq_fallback_model() != model else []):
        cb = limits.BudgetCallback(m, ctx.deadline)
        ex = ag._make_llm(m).with_structured_output(SqlOut, method="json_schema")
        with ctx.lock:
            ctx.llm_calls += 1
        try:
            out = ag.with_provider_retry(lambda: ex.invoke([("system", system), ("user", user)], config={"callbacks": [cb]}), deadline=ctx.deadline, model=m)
        except ag.ProviderLimit:
            if m == model and config.groq_fallback_model() and config.groq_fallback_model() != model:
                continue                                         # primary quota gone: try the fallback model
            raise
        ctx.tokens_used += cb.spent
        if out is None:
            raise RuntimeError("no structured response")
        return out
    raise RuntimeError("no model available")


def answer(ctx, conn, question: str, route_label: str = "sql"):
    """Return a domain Answer built from the SQL result, or None when the model/limits are unavailable."""
    from investigator.domain.answers import Answer, Claim
    key = cache.make_key("sql", "sql", question, None, cache.corpus_version(conn), config.groq_model())
    cached = cache.get(conn, key)
    out: SqlOut | None = SqlOut(**cached) if cached else None
    cols = rows = None
    error = None
    if out:
        try:
            cols, rows = run_sql(conn, out.sql)
        except Exception as e:                                  # cached query no longer works: regenerate
            out, cols, rows = None, None, None
    if out is None:
        if not limits.LLM_SLOT.acquire(timeout=max(1.0, (ctx.deadline - __import__("time").monotonic() - 6)) if ctx.deadline else 30.0):
            return None
        try:
            prev = None
            for attempt in (0, 1):
                out = _generate(ctx, conn, question, error, prev)
                try:
                    cols, rows = run_sql(conn, out.sql)
                    error = None
                    break
                except (SqlRejected, Exception) as e:           # one repair round with the error text
                    prev, error = out.sql, str(e).splitlines()[0][:200]
                    try:
                        conn.rollback()
                    except Exception:
                        pass
        finally:
            limits.LLM_SLOT.release()
        if error or rows is None:
            return None
        cache.put(conn, key, "sql", "sql", cache.corpus_version(conn), out.model_dump())
    shown = rows[:MAX_ROWS]
    tbl = [{c: _jsonable(v) for c, v in zip(cols, r)} for r in shown]
    a = Answer(question, "", {"company": None, "geography": None, "metric": None, "baseline": None, "current": None, "cutoff": None})
    n = len(rows)
    capped = n > MAX_ROWS
    if not shown:
        a.direct_answer = "The query ran but returned no rows, so the corpus has nothing that answers this. " + out.explanation
        a.claims.append(Claim("The generated query over the corpus returned no rows.", "unsupported", []))
    else:
        a.direct_answer = f"{out.title}: {'first ' if capped else ''}{len(shown)} row{'s' if len(shown) != 1 else ''} from a read-only query over the corpus. {out.explanation}"
        a.tables.append({"title": out.title, "rows": tbl})
    a.tables.append({"title": "Query used", "rows": [{"sql": out.sql}]})
    a.gaps.append("This result comes from a model-written read-only SQL query over curated views, so its rows are not individually linked to a source page; use the source_file and evidence_id columns where present, and check the query shown below.")
    if capped:
        a.gaps.append(f"Only the first {MAX_ROWS} rows are shown.")
    return a
