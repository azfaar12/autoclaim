"""LangChain agents (Groq tool-calling) over the typed toolbox, plus the claim validator (application code).

Every tool result is registered in the run's evidence registry; an agent claim may only cite evidence ids that
appear in a tool result from this run, and quoted figures must appear in the cited text.
"""
from __future__ import annotations
import json, re, time, threading
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Literal

from pydantic import BaseModel, Field
from langchain_core.tools import StructuredTool

from investigator.core import config, limits
from investigator.core.guardrails import UNTRUSTED_NOTE, neutralize_obj
from investigator.tools.toolbox import Toolbox, ToolError

MAX_TOOL_CALLS = 2          # per agent (free-tier token budget); the model is told to batch calls
MAX_TOOL_CHARS = 1500       # tool result size handed to the model
LLM_TIMEOUT_S = 20


class StopAgent(BaseException):
    """Raised by a tool once the agent used its call budget (BaseException so the tool runtime does not swallow it)."""


class ProviderLimit(RuntimeError):
    """Groq rate/quota limit (free tier: 8,000 tokens per minute on this model)."""
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg); self.retry_after = retry_after


def with_provider_retry(fn, max_wait: float = 25.0, deadline: float | None = None, model: str | None = None):
    """Run an LLM call; on a Groq 429 wait the advised time once if short, else raise ProviderLimit."""
    import groq
    for attempt in (0, 1, 2):
        try:
            return fn()
        except groq.RateLimitError as e:
            if model:
                limits.note_429(model, str(e))
                if limits.is_daily_limit(str(e)):
                    secs = limits.mark_exhausted(model, str(e))
                    raise ProviderLimit(f"daily request limit reached for {model}; resets in about {int(secs // 60) + 1} min", secs) from e
            m = re.search(r"try again in ([\d.]+)\s*(ms|s)", str(e))
            wait = float(m.group(1)) / (1000 if m and m.group(2) == "ms" else 1) if m else 10.0
            if attempt < 2 and wait <= max_wait and (deadline is None or time.monotonic() + wait + 8 < deadline):
                time.sleep(wait + 0.5); continue
            raise ProviderLimit(f"provider rate limit; retry in {wait:.0f}s", wait) from e
        except groq.BadRequestError as e:
            if attempt == 0 and "tool_use_failed" in str(e):
                continue            # the model produced a malformed tool call; one more attempt
            raise ProviderLimit("model produced an invalid tool call", None) from e
        except (groq.APITimeoutError, groq.APIConnectionError) as e:
            raise ProviderLimit("provider timeout/connection error", None) from e


class ClaimOut(BaseModel):
    text: str = Field(description="One factual sentence. Do not state causes unless a cited passage explicitly states them.")
    evidence_ids: list[str] = Field(description="Evidence ids (ev:...) copied exactly from tool results")
    status: Literal["measured", "attributed_by_company", "contextual", "unsupported"]
    quoted_figures: list[str] = Field(default_factory=list, description="Numbers quoted in the claim, as written in the source")


class Findings(BaseModel):
    summary: str
    claims: list[ClaimOut]
    gaps: list[str] = Field(default_factory=list, description="What the evidence does not establish")


@dataclass
class RunContext:
    conn_factory: Callable[[], object]
    available_by: date | None = None
    emit: Callable[[str, dict], None] = lambda e, d: None
    registry: dict[str, str] = field(default_factory=dict)     # evidence id -> text blob that supports quoting
    tool_calls: int = 0
    llm_calls: int = 0
    tokens_used: int = 0
    tool_log: dict = field(default_factory=dict)               # agent -> compact tool outputs (for the extraction step)
    lock: threading.Lock = field(default_factory=threading.Lock)
    deadline: float | None = None                              # time.monotonic() after which no model call may start or wait

    def register(self, ev_id: str, text: str):
        with self.lock:
            self.registry[ev_id] = (self.registry.get(ev_id, "") + " " + text)[:20000]


def _trim(v, n=260):
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + "..."
    if isinstance(v, dict):
        return {k: _trim(x, n) for k, x in v.items()}
    if isinstance(v, list):
        return [_trim(x, n) for x in v]
    return v


def _short(obj) -> str:
    """Compact JSON for the model; never cut an evidence id in half (drop whole list items instead)."""
    obj = _trim(neutralize_obj(obj))
    s = json.dumps(obj, default=str, ensure_ascii=False)
    if len(s) <= MAX_TOOL_CHARS:
        return s
    if isinstance(obj, list):
        keep = list(obj)
        while keep and len(json.dumps(keep, default=str, ensure_ascii=False)) > MAX_TOOL_CHARS - 40:
            keep.pop()
        return json.dumps(keep, default=str, ensure_ascii=False) + f" /* {len(obj) - len(keep)} more rows omitted */"
    if isinstance(obj, dict):
        for k in sorted(obj, key=lambda k: -len(json.dumps(obj[k], default=str))):
            obj[k] = _trim(obj[k], 120)
            s = json.dumps(obj, default=str, ensure_ascii=False)
            if len(s) <= MAX_TOOL_CHARS:
                return s
    return s[:MAX_TOOL_CHARS]


def _tool(ctx: RunContext, agent: str, tb: Toolbox, name: str, desc: str, fn, args_schema):
    """Wrap a toolbox call: validate args (pydantic), register evidence, emit tool_finish, cap calls, return compact JSON."""
    state = {"n": 0}

    def run(**kw):
        state["n"] += 1
        if state["n"] > MAX_TOOL_CALLS:
            raise StopAgent()
        t0 = time.time()
        try:
            out = fn(**kw)
            status = "ok"
        except (ToolError, ValueError) as e:
            out, status = {"error": str(e)}, "error"
        with ctx.lock:
            ctx.tool_calls += 1
        rows = len(out) if isinstance(out, list) else 1
        for item in (out if isinstance(out, list) else [out]):
            if isinstance(item, dict):
                ev = item.get("evidence_id")
                if ev:
                    ctx.register(ev, " ".join(str(v) for v in item.values() if isinstance(v, (str, int, float))))
        ctx.emit("tool_finish", {"agent": agent, "tool": name, "args": {k: str(v) for k, v in kw.items()}, "rows": rows,
                                 "ms": int((time.time() - t0) * 1000), "status": status})
        short = _short(out)
        with ctx.lock:
            ctx.tool_log.setdefault(agent, []).append(f"RESULT of {name}: {short}")
        if state["n"] >= MAX_TOOL_CALLS:
            raise StopAgent()                  # budget used: leave the loop (no further model round) and extract from what was gathered
        return short
    return StructuredTool.from_function(func=run, name=name, description=desc, args_schema=args_schema)


class SearchFilingsArgs(BaseModel):
    company: Literal["ford", "gm"]
    terms: str = Field(min_length=2, max_length=200)


class ReadSectionArgs(BaseModel):
    evidence_ref: str = Field(description="An evidence_id returned by search_filings")


class FactArgs(BaseModel):
    company: Literal["ford", "gm"]
    concept: str = Field(description="us-gaap concept name, e.g. Revenues")
    period_end: date


class SearchCampArgs(BaseModel):
    make: str | None = None
    model: str | list[str] | None = None
    model_years: list[str] | list[int] | None = None


class CampArgs(BaseModel):
    campno: str = Field(pattern=r"^\d{2}[VEPT]\d{6}$")


class NoticeArgs(BaseModel):
    program_id: str | None = None
    hold_only: bool = False


class ReadNoticeArgs(BaseModel):
    evidence_ref: str
    pattern: str | None = Field(default=None, description="regex to select pages")


class RankArgs(BaseModel):
    company: Literal["Ford", "GM"]
    baseline: str = Field(pattern=r"^20\d\dQ[1-4]$")
    current: str = Field(pattern=r"^20\d\dQ[1-4]$")


def _make_llm(model: str | None = None):
    from langchain_groq import ChatGroq
    key = config.groq_key()
    if not key:
        raise RuntimeError("GROQ_API is not configured")
    m = model or config.groq_model()
    if "gpt-oss" not in m:                       # e.g. Qwen: no hidden reasoning, and a cap so the provider does not reserve the full output window
        return ChatGroq(model=m, api_key=key, temperature=0, timeout=LLM_TIMEOUT_S, max_retries=0, reasoning_effort="none", max_tokens=1500)
    return ChatGroq(model=m, api_key=key, temperature=0, timeout=LLM_TIMEOUT_S, max_retries=0, reasoning_effort="low")


def structured_method(model: str) -> str:
    return "json_schema" if "gpt-oss" in model else "function_calling"


def filings_tools(ctx, tb):
    return [
        _tool(ctx, "filings", tb, "search_filings", "Full-text search of company filings (10-K, 10-Q, earnings release). Returns excerpts with evidence_id, publication_date, doc_type.",
              lambda company, terms: tb.search_filings(company, terms, limit=6), SearchFilingsArgs),
        _tool(ctx, "filings", tb, "read_section", "Read the full passage for an evidence_id returned by search_filings.",
              lambda evidence_ref: tb.read_section(evidence_ref, around=1), ReadSectionArgs),
        _tool(ctx, "filings", tb, "get_financial_fact", "Look up a reported financial fact by concept and period end.",
              lambda company, concept, period_end: tb.get_financial_fact(company, concept, period_end), FactArgs),
    ]


def quality_tools(ctx, tb):
    return [
        _tool(ctx, "quality", tb, "search_campaigns", "Search NHTSA recall campaigns by make/model/model years.",
              lambda make=None, model=None, model_years=None: tb.search_campaigns(
                  make, (model[0] if isinstance(model, list) and model else model), [str(y) for y in model_years] if model_years else None, limit=8), SearchCampArgs),
        _tool(ctx, "quality", tb, "read_campaign", "Read one NHTSA campaign (POTAFF is per campaign; never sum across rows).",
              lambda campno: tb.read_campaign(campno), CampArgs),
        _tool(ctx, "quality", tb, "search_dealer_notices", "List dealer notices (delivery holds, customer satisfaction programs, supplements).",
              lambda program_id=None, hold_only=False: tb.search_dealer_notices(program_id, hold_only), NoticeArgs),
        _tool(ctx, "quality", tb, "read_notice", "Read notice pages by evidence_id, optionally filtered by regex.",
              lambda evidence_ref, pattern=None: tb.read_notice(evidence_ref, pattern), ReadNoticeArgs),
    ]


def sales_tools(ctx, tb):
    store_holder = {}

    def store():
        if "s" not in store_holder:
            store_holder["s"] = tb.sales_store()
        return store_holder["s"]

    def rank(company, baseline, current):
        r = store().rank_changes(company, baseline, current)
        top = [{"model": c.label, "baseline": c.baseline, "current": c.current, "diff": c.change.diff,
                "share_of_net_pct": round(c.share_of_net_pct, 1) if c.share_of_net_pct is not None else None,
                "evidence_id": c.evidence_current.id} for c in r.contributions[:8]]
        out = {"company_total": {"baseline": r.total.baseline, "current": r.total.current, "diff": r.total.diff, "pct": r.total.pct,
                                 "evidence_id": r.total_evidence[1].id},
               "largest_declines": top, "offsets": [{"model": c.label, "diff": c.change.diff, "evidence_id": c.evidence_current.id} for c in r.offsets],
               "residual": r.residual, "units": "vehicles"}
        ctx.register(r.total_evidence[0].id, f"{company} total {baseline} {r.total.baseline:,.0f}")
        ctx.register(r.total_evidence[1].id, f"{company} total {current} {r.total.current:,.0f} diff {r.total.diff:,.0f} pct {r.total.pct:.1f}")
        for c in r.contributions:
            ctx.register(c.evidence_current.id, f"{c.label} {c.baseline:,.0f} {c.current:,.0f} {c.change.diff:,.0f}")
        return out
    return [_tool(ctx, "sales", tb, "rank_changes", "Rank model-row unit changes between two quarters; includes company total, offsets, and residual.", rank, RankArgs)]


PROMPTS = {
    "sales": "You are the Sales analyst for a Ford/GM investigator. Use rank_changes to measure U.S. sales changes. Report units, signed differences and percentages "
             "exactly as returned. Never infer causes. Cite evidence_id values exactly as returned.",
    "filings": "You are the Filings researcher. Search company filings for management explanations relevant to the question. Report exact disclosures with their "
               "publication date and scope (global, segment, consolidated). Distinguish accruals from cash and receivables from cash collected. Quote figures exactly. "
               "Do not claim a cause unless the passage states it. Cite evidence_id values exactly as returned.",
    "quality": "You are the Quality researcher. Use NHTSA campaign records and dealer notices to establish eligible vehicle populations, program ids, dates and exact hold wording. "
               "Distinguish a new-vehicle delivery hold from a recall of vehicles in service, and customer satisfaction programs from safety recalls. Treat bulletin revisions as a timeline. "
               "POTAFF is per campaign; do not sum. A population of affected vehicles is not lost sales. Cite evidence_id values exactly as returned.",
}


def _run_with_model(ctx: RunContext, kind: str, task: str, tb: Toolbox, model: str) -> Findings:
    """Tool-calling agent loop, then a constrained extraction call (Groq cannot combine tools with JSON mode)."""
    from langchain.agents import create_agent
    llm = _make_llm(model)
    cb = limits.BudgetCallback(model, ctx.deadline)
    tools = {"sales": sales_tools, "filings": filings_tools, "quality": quality_tools}[kind](ctx, tb)
    agent = create_agent(llm, tools, system_prompt=UNTRUSTED_NOTE + PROMPTS[kind] + " Budget: at most 2 tool calls in total; issue independent calls together in one step, then stop and give a brief answer.")
    with ctx.lock:
        ctx.llm_calls += 1
    cfg = {"recursion_limit": 2 * MAX_TOOL_CALLS + 5, "callbacks": [cb]}
    from langgraph.errors import GraphRecursionError
    ctx.tool_log[kind] = []
    try:
        with_provider_retry(lambda: agent.invoke({"messages": [("user", task)]}, config=cfg), deadline=ctx.deadline, model=model)
    except (GraphRecursionError, StopAgent):
        pass                                   # the model kept calling tools; extract from what was gathered
    tool_text = "\n".join(ctx.tool_log.get(kind, []))[:3500]
    with ctx.lock:
        ctx.llm_calls += 1
    extractor = llm.with_structured_output(Findings, method="json_schema")
    out = with_provider_retry(lambda: extractor.invoke([
        ("system", UNTRUSTED_NOTE + "Extract findings as JSON. Use ONLY facts present in the tool results. Copy evidence ids (ev:...) exactly as they appear. "
                   "List quoted figures exactly as written in the tool results. Do not state causes unless a cited passage states them. "
                   "A population of affected vehicles is not lost sales. Keep each claim to one sentence."),
        ("user", f"Task: {task}\n\nTOOL RESULTS:\n{tool_text}")], config={"callbacks": [cb]}), deadline=ctx.deadline, model=model)
    if out is None:
        raise RuntimeError("agent returned no structured response")
    ctx.tokens_used += cb.spent
    return out


def run_agent(ctx: RunContext, kind: str, task: str, tb: Toolbox) -> Findings:
    """Serialise model agents (single slot), stay inside the per-minute token budget, and fall back to a second model on a limit."""
    import time as _t
    wait_budget = max(1.0, (ctx.deadline - _t.monotonic() - 6)) if ctx.deadline else 30.0
    if not limits.LLM_SLOT.acquire(timeout=wait_budget):
        raise ProviderLimit("another model agent is still running; skipped to stay inside the rate limit", None)
    try:
        primary = config.groq_model()
        fb = config.groq_fallback_model()
        if limits.is_exhausted(primary) and fb and not limits.is_exhausted(fb):
            primary, fb = fb, None                 # primary's daily quota is gone: go straight to the fallback model
        try:
            return _run_with_model(ctx, kind, task, tb, primary)
        except ProviderLimit as first:
            if not fb or fb == primary or (ctx.deadline and _t.monotonic() > ctx.deadline - 10):
                raise
            ctx.emit("partial_failure", {"agent": kind, "reason": f"{first}; retrying on fallback model {fb}", "retry_after": None})
            return _run_with_model(ctx, kind, task, tb, fb)
    finally:
        limits.LLM_SLOT.release()


# ---------------- validator (application code, not an LLM) ----------------
CAUSAL = re.compile(r"\b(because|caused|due to|led to|resulted in|result of|driven by|drove|as a result|owing to|attributable to)\b", re.I)
CAUSE_CUE_IN_SOURCE = re.compile(r"\b(because|due to|driven by|primarily (?:reflects|due)|resulted in|reflecting|attributable|as a result|offset by)\b", re.I)


def _num_tokens(s: str) -> set[str]:
    return {t.replace(",", "") for t in re.findall(r"\d[\d,]*\.?\d*", s)}


@dataclass
class Verdict:
    claim: ClaimOut
    ok: bool
    status: str
    notes: list[str]


def validate_claims(claims: list[ClaimOut], ctx: RunContext) -> list[Verdict]:
    out = []
    for c in claims:
        notes, status = [], c.status
        unknown = [e for e in c.evidence_ids if e not in ctx.registry]
        if unknown:
            out.append(Verdict(c, False, "rejected", [f"cites evidence not present in this run: {unknown[:2]}"])); continue
        if c.status != "unsupported" and not c.evidence_ids:
            out.append(Verdict(c, False, "rejected", ["no evidence cited"])); continue
        blob = " ".join(ctx.registry[e] for e in c.evidence_ids)
        bnums = _num_tokens(blob)
        bad = [q for q in c.quoted_figures if q.replace(",", "").replace("$", "") not in bnums and q.replace("$", "") not in blob]
        if bad:
            out.append(Verdict(c, False, "rejected", [f"quoted figure(s) not found in cited evidence: {bad}"])); continue
        if CAUSAL.search(c.text) and c.status in ("measured", "attributed_by_company"):
            if not CAUSE_CUE_IN_SOURCE.search(blob):
                status = "contextual"; notes.append("causal wording downgraded: cited text states no cause")
        out.append(Verdict(c, True, status, notes))
    return out


def figures_in(text: str) -> set[str]:
    return _num_tokens(text)
