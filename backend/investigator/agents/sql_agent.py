"""General-question agent: the model plans one read-only SELECT over curated views and/or a filing text search; application code validates and runs both.

The model never sees credentials and never executes anything. Guard layers, all enforced here:
  1. sqlglot parses the text: exactly one SELECT, only analytics.* views, no risky functions;
  2. the connection is read-only with a statement timeout and the search_path is the analytics schema;
  3. results are capped; chat-private documents are excluded by the views themselves.
"""
from __future__ import annotations
import hashlib, logging, re, time
from decimal import Decimal
from datetime import date, datetime
from typing import Any
import sqlglot
from sqlglot import exp
from pydantic import BaseModel, Field
from investigator.agents import factory as ag
from investigator.core import config, guardrails, limits
from investigator.services import cache

log = logging.getLogger(__name__)
MAX_ROWS = 100
ALLOWED = {"sales_figures", "annual_us_sales", "recall_campaigns", "recall_vehicles", "documents"}
ALLOWED_FUNCS = {"generate_series", "unnest", "to_char", "date_trunc", "regexp_replace", "initcap", "array_length", "cardinality", "extract", "round", "abs", "coalesce", "nullif", "greatest", "least", "lower", "upper", "position", "split_part"}
ROWS_TOKEN_CAP = 2500
# Functions that sqlglot recognises by type (so they are not `Anonymous`). Anything typed that is not listed is rejected too.
ALLOWED_TYPED = {"and", "or", "not", "xor", "array", "array_contains_all", "array_overlaps", "array_contains", "array_agg", "array_size", "array_to_string", "string_to_array",
                 "avg", "sum", "count", "min", "max", "round", "abs", "ceil", "floor", "sqrt", "power", "pow", "ln", "log", "mod", "sign", "coalesce", "nullif", "greatest", "least",
                 "case", "if", "cast", "try_cast", "extract", "date_trunc", "timestamp_trunc", "to_char", "current_date", "current_timestamp", "lower", "upper", "length", "substring",
                 "trim", "concat", "concat_ws", "replace", "initcap", "regexp_replace", "regexp_like", "row_number", "rank", "dense_rank", "lag", "lead", "first_value", "last_value",
                 "nth_value", "ntile", "percent_rank", "cume_dist", "group_concat", "string_agg", "stddev", "variance", "exists", "any", "all", "unnest", "explode", "generate_series",
                 "date_diff", "datediff", "date_add", "date_sub", "year", "month", "day", "quarter", "str_position", "left", "right", "split_part"}


class SqlOut(BaseModel):
    sql: str = Field(description="One PostgreSQL SELECT statement using only the listed views, or an empty string if only filing text can answer.")
    search: str = Field(description="One to three keywords to search the text of company filings (10-K, 10-Q, earnings release), or an empty string if figures alone answer.")
    company: str = Field(description="'ford', 'gm', or an empty string for both.")
    title: str = Field(description="Short plain-language heading for the answer, with NO numbers except years and quarters.")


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
        elif isinstance(node, exp.Func) and not isinstance(node, exp.Anonymous) and node.sql_name().lower() not in ALLOWED_TYPED:
            raise SqlRejected(f"function not allowed: {node.sql_name()}")
    return sql


def run_sql(conn, sql: str) -> tuple[list[str], list[tuple]]:
    sql = validate_sql(sql)
    conn.rollback()
    conn.read_only = True
    try:
        with conn.cursor() as cur:
            cur.execute("set local role analytics_reader")          # last line of defence: this role can read only the analytics views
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
         "level 'company_total' is the all-vehicles row, 'model' rows are single models; status 'value' means a reported figure (do not filter on any other status word). RULE: for any quarterly figure ALWAYS filter source_column = 'q_cur' (use 'ytd_cur' only for year-to-date); without it the same figure is counted several times and totals double. The same period can also appear once per source document: use DISTINCT or keep the latest publication_date. Quarterly rows may exist for the same period under several source_column values "
         "(q_cur = the quarter, q_prev = the same quarter a year earlier, ytd_*): prefer source_column='q_cur' for the quarter itself. "
         "recall_campaigns.makes is an array of upper-case makes, e.g. makes @> ARRAY['FORD']. Never sum vehicles_potentially_affected across campaigns as if they were distinct vehicles; say 'campaign-level populations' if you total them. "
         "annual_us_sales holds both basis 'us_sales' and 'us_wholesales' and repeats a year once per source document: filter basis = 'us_sales' unless wholesales are asked for, and use DISTINCT. "
         "Its powertrain is 'total', 'electric', 'hybrid' or 'internal_combustion'. Recall component text is upper case. "
         "For sales_figures also select its evidence_id column in the final SELECT, one row per figure (when the same period appears in several documents keep the newest publication_date, e.g. DISTINCT ON (period, label) ... ORDER BY period, label, publication_date DESC inside a subquery), so each figure can link to its source page. "
         "Return at most 50 rows with ORDER BY. Use only the listed views.")

PROMPT = (ag.UNTRUSTED_NOTE + "You plan how to answer a question about Ford and GM U.S. sales, NHTSA recalls and company filings. "
          "Figures come from SQL; opinions, reasons, risks, outlook and anything a company said come from the filing text search. Use both when the question needs both. "
          "How a model or company did, performed or is selling is a question about figures: query sales_figures and leave search empty. "
          "For one year of a model's sales, return its quarters with a total_of_listed_quarters column, sum(value) OVER () with no ORDER BY, so the total is computed here. "
          "Compute every total, difference and percentage the question asks for inside the SQL (round percentages to 1 decimal) and give columns readable names, "
          "because nothing is calculated afterwards. To compare periods, return each period's value and the change.\n"
          "Views (schema analytics):\n{schema}\n{hints}\n{available}")


def available_text(conn) -> str:
    """What exists, so the model uses real spellings and periods instead of guessing."""
    out = []
    for company, lo, hi, labels in conn.execute("""select company, min(period) filter (where period_type = 'quarter'), max(period) filter (where period_type = 'quarter'),
            string_agg(distinct label, ', ') filter (where level in ('model', 'company_total')) from analytics.sales_figures group by company order by company""").fetchall():
        out.append(f"{company} quarterly sales {lo} to {hi}; labels: {labels}")
    lo, hi = conn.execute("select min(year), max(year) from analytics.annual_us_sales").fetchone()
    out.append(f"annual_us_sales years {lo} to {hi}")
    return "\n".join(out)


def _jsonable(v: Any):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    if isinstance(v, list):
        return ", ".join(str(_jsonable(x)) for x in v)
    return v


class _RawJson:
    """For models without reliable JSON-schema support (e.g. Qwen on Groq): ask for a JSON object in plain text and parse it."""
    def __init__(self, llm):
        self.llm = llm

    def invoke(self, msgs, config=None):
        sys_, usr = msgs
        sys_ = (sys_[0], sys_[1] + '\nReply with ONE JSON object and nothing else: {"sql": "...", "search": "...", "company": "...", "title": "..."}. Put the SQL on a single JSON string.')
        raw = self.llm.invoke([sys_, usr], config=config).content
        raw = re.sub(r"<think>.*?</think>", "", raw if isinstance(raw, str) else "", flags=re.S)
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise ValueError("model returned no JSON")
        return SqlOut.model_validate_json(m.group(0), strict=False)


def _structured(model: str):
    llm = ag._make_llm(model)
    return llm.with_structured_output(SqlOut, method="json_schema") if "gpt-oss" in model else _RawJson(llm)


def _generate(ctx, conn, question: str, error: str | None, previous: str | None) -> SqlOut:
    model = config.groq_model()
    if limits.is_exhausted(model) and config.groq_fallback_model():
        model = config.groq_fallback_model()
    user = question if not error else f"{question}\n\nYour previous query was:\n{previous}\nIt failed: {error}\nWrite a corrected query."
    system = PROMPT.format(schema=schema_text(conn), hints=HINTS, available=available_text(conn))
    chain = [m for m in config.groq_chain() if not limits.is_exhausted(m)] or config.groq_chain()
    for m in chain:
        cb = limits.BudgetCallback(m, ctx.deadline)
        ex = _structured(m)
        with ctx.lock:
            ctx.llm_calls += 1
        try:
            out = ag.with_provider_retry(lambda: ex.invoke([("system", system), ("user", user)], config={"callbacks": [cb]}), deadline=ctx.deadline, model=m)
        except ag.ProviderLimit:
            if m != chain[-1]:
                continue                                         # this model's quota is gone: try the next one
            raise
        ctx.tokens_used += cb.spent
        if out is None:
            raise RuntimeError("no structured response")
        return out
    raise RuntimeError("no model available")


def _window(text: str, words: list[str], size: int = 600) -> str:
    """The part of a passage around the first keyword, so the quote shown is the relevant one."""
    low = text.lower()
    hits = [i for i in (low.find(w[:6]) for w in words) if i >= 0]
    start = max(0, (min(hits) if hits else 0) - size // 3)
    if start:
        start = text.find(" ", start) + 1
    part = " ".join(text[start:start + size].split())
    return ("… " if start else "") + part + (" …" if start + size < len(text) else "")


def filing_quotes(tb, company: str, terms: str, limit: int = 4) -> list[dict]:
    """Newest matching passage per document. Goes through the Toolbox, so cutoff and chat-private rules apply."""
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]+", terms) if len(w) > 2]
    hits = []
    for co in ([company] if company in ("ford", "gm") else ["ford", "gm"]):
        hits += [{**h, "company_name": {"ford": "Ford", "gm": "GM"}[co]} for h in tb.search_filings(co, terms, limit=30)]
    best: dict[str, dict] = {}
    for h in hits:                                  # hits arrive most relevant first
        best.setdefault((h["company_name"], h["doc_type"], h["publication_date"]), h)   # one filing can be loaded as both PDF and HTML
    newest = sorted(best.values(), key=lambda h: str(h["publication_date"] or ""), reverse=True)[:limit]
    for h in newest:
        h["quote"] = guardrails.neutralize(_window(tb.read_section(h["evidence_id"])["text"], words))
    return newest


def answer(ctx, conn, question: str, tb, cutoff: date | None = None):
    """Return a domain Answer built from a query result and/or filing quotes, or None when the model could not plan it."""
    version = cache.corpus_version(conn)
    tag = hashlib.sha256((PROMPT + HINTS).encode()).hexdigest()[:8]           # a changed prompt must not serve old plans
    key = cache.make_key("sql", f"general-{tag}", question, cutoff, version, config.groq_model())
    cached = cache.get(conn, key)
    out: SqlOut | None = SqlOut(**cached) if cached else None
    cols = rows = None
    error = None
    if out and out.sql and not cutoff:
        try:
            cols, rows = run_sql(conn, out.sql)
        except Exception:                                  # cached query no longer works: regenerate
            out, cols, rows = None, None, None
    if out is None:
        if not limits.LLM_SLOT.acquire(timeout=max(1.0, ctx.deadline - time.monotonic() - 6) if ctx.deadline else 30.0):
            return None
        try:
            prev = None
            for attempt in (0, 1):
                out = _generate(ctx, conn, question, error, prev)
                if not out.sql.strip() or cutoff:
                    error = None
                    break
                try:
                    cols, rows = run_sql(conn, out.sql)
                    if not rows and attempt == 0 and not out.search:          # an empty result is often a wrong filter: one retry
                        prev, error = out.sql, "it returned no rows; recheck the filters and value spellings (company 'ford', makes @> ARRAY['FORD'], report_year, source_column = 'q_cur')"
                        continue
                    error = None
                    break
                except Exception as e:                      # one repair round with the error text
                    prev, error, rows = out.sql, str(e).splitlines()[0][:200], None
                    conn.rollback()
        finally:
            limits.LLM_SLOT.release()
        if not error:
            conn.rollback()
            conn.read_only = False                          # the toolbox left the connection read-only; only this cache write needs it
            cache.put(conn, key, "sql", "sql", version, out.model_dump())
    conn.rollback()
    conn.read_only = True
    quotes = filing_quotes(tb, out.company, out.search) if out.search.strip() else []
    if error:
        log.warning("general question: query failed: %s | %s", error, out.sql)
        if not quotes:
            return None
    return _build(question, out, cols, rows or [], quotes, cutoff, _known_evidence(conn, cols, rows or []))


def _known_evidence(conn, cols, rows: list) -> set[str]:
    """Evidence ids in the result that really exist as sales observations; anything else the model typed is ignored."""
    if not cols or "evidence_id" not in cols:
        return set()
    i = cols.index("evidence_id")
    ids = sorted({r[i] for r in rows[:MAX_ROWS] if isinstance(r[i], str) and len(r[i]) < 300})
    if not ids:
        return set()
    return {x[0] for x in conn.execute("select evidence_id from sales_observations where evidence_id = any(%s)", [ids]).fetchall()}


def _cell(v) -> str:
    return f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) and not (isinstance(v, int) and 1900 <= v <= 2100) else str(v)


def _build(question: str, out: SqlOut, cols, rows: list, quotes: list[dict], cutoff, known: set[str] | None = None):
    from investigator.domain.answers import Answer, Claim
    from investigator.domain.evidence import Evidence
    a = Answer(question, "", {"company": None, "geography": None, "metric": None, "baseline": None, "current": None, "cutoff": str(cutoff) if cutoff else None})
    shown = [{c: _jsonable(v) for c, v in zip(cols, r)} for r in rows[:MAX_ROWS]]
    if shown and all(v is None for r in shown for v in r.values()):      # an aggregate over nothing is not a result
        shown = []
    title = out.title.strip().rstrip(".") or "Result"
    linked = 0
    if shown and "evidence_id" in shown[0]:
        from investigator.tools.toolbox import parse_ev
        seen: set[str] = set()
        for r in shown:
            eid = r.pop("evidence_id", None)
            if not eid or eid not in (known or set()) or eid in seen or linked >= 10:
                continue
            seen.add(eid)
            file, ref, loc = parse_ev(eid)
            text = ", ".join(f"{k.replace('_', ' ')} {_cell(v)}" for k, v in r.items() if v is not None)
            a.claims.append(Claim(text, "measured", [a.ev(Evidence(file, ref, loc, None, text[:200]))]))
            linked += 1
    if shown:
        a.tables.append({"title": title, "rows": shown})
        a.gaps.append("These figures come from a lookup the AI wrote over the loaded documents. Open the query to check it." + (" Each finding links to the page it was read from." if linked else " Individual rows are not linked to a source page."))
    for q in quotes:
        ev = a.ev(Evidence(q["file"], q["ref"], q["locator"], None, q["quote"]))
        a.claims.append(Claim(f"{q['company_name']} {q['doc_type']} published {q['publication_date']}: “{q['quote']}”", "attributed_by_company", [ev]))
    if not shown and not quotes:
        a.direct_answer = "The data for this question is not available in the loaded documents."
        a.claims.append(Claim("Nothing in the loaded documents matched this question.", "unsupported", []))
    else:
        where = " and ".join(w for w, on in (("the table below", shown), ("the findings", quotes or linked)) if on)
        a.direct_answer = f"{title}. See {where}."
    if out.sql and cols is not None:
        a.tables.append({"title": "Query used", "rows": [{"sql": out.sql}]})
    if cutoff:
        a.gaps.append(f"Because you asked as of {cutoff}, only filings published by that date were searched.")
    if re.search(r"sum\s*\(\s*(\w+\.)?vehicles_potentially_affected", out.sql, re.I):
        a.gaps.append("This query adds up vehicles potentially affected across campaigns. A vehicle covered by several recalls is counted once per recall, so such totals overstate the number of distinct vehicles.")
    if len(rows) > MAX_ROWS:
        a.gaps.append(f"Only the first {MAX_ROWS} rows are shown.")
    return a
