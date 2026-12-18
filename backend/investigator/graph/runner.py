"""LangGraph orchestration: coordinator -> sales -> (filings || quality) -> join -> validate -> compose.

Numbers and base claims are produced by deterministic, tool-backed code; Groq agents add researched findings that
must pass the validator. Provider limits or timeouts degrade to verified partial results with a visible status.
"""
from __future__ import annotations
import operator, os, time
from datetime import date
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import StateGraph, START, END

from investigator.agents import factory as ag, sql_agent
from investigator.graph import planner as inv, followup
from investigator.domain import builders
from investigator.domain.answers import Answer, Claim
from investigator.domain.evidence import Evidence
from investigator.tools.toolbox import Toolbox
from investigator.services import cache
from investigator.core import config

LLM_BRANCH_DEADLINE_S = 85.0     # per-run budget for optional LLM branches (browser > Next > FastAPI > this > Groq call)

ROUTE_AGENTS = {
    "delivery_hold": ("quality", "filings"),
    "bolt": ("filings",),
    "lost_sales": (),
    "cutoff_sales": ("filings",),
    "forecast": ("filings",),
}

TASKS = {
    "quality": "Find new-vehicle delivery holds or recalls involving Ford F-150 or Super Duty (F-Series family) in 2025. Report program ids, dates, populations and type.",
    "filings": "Find what Ford's Q3 2025 filings and earnings release say about F-Series production or wholesales. Report scope and publication date; no causal claims unless stated.",
}
FORECAST_TASK = "Find what Ford's latest filings say about its outlook and key risks for U.S. vehicle demand and sales (tariffs, EV demand, pricing, supply). Quote exact wording with publication date and scope; no causal claims unless stated."
BOLT_TASK = "Find what GM's 10-K says about the Chevrolet Bolt recall accrual and the LG reimbursement receivable. Separate accrual from cash and receivable from cash collected."


TOOL_AGENT = {"load_sales": "sales", "search_filings": "filings", "read_section": "filings", "get_financial_fact": "filings",
              "search_campaigns": "quality", "read_campaign": "quality", "search_dealer_notices": "quality", "read_notice": "quality"}


class State(TypedDict, total=False):
    question: str
    state_in: dict
    plan: Any
    answer: Any
    branch_status: Annotated[list, operator.add]       # [{agent, status, detail, ms}]
    agent_claims: Annotated[list, operator.add]
    notes: Annotated[list, operator.add]
    mode: str


class Runner:
    def __init__(self, conn_factory: Callable, emit: Callable[[str, dict], None], mode: str = "auto", available_by: date | None = None, conversation_id: str | None = None):
        self.conversation_id = conversation_id
        self.conn_factory, self.emit, self.mode = conn_factory, emit, mode
        self.ctx = ag.RunContext(conn_factory, available_by, emit)
        self.t0 = time.time()
        self.ctx.deadline = time.monotonic() + LLM_BRANCH_DEADLINE_S
        self.use_llm = (mode == "llm") or (mode == "auto" and bool(ag.config.groq_key()))

    def _remaining(self) -> float:
        return LLM_BRANCH_DEADLINE_S - (time.time() - self.t0)

    # ---- nodes ----
    def coordinator(self, s: State) -> dict:
        pl = inv.plan(s["question"], s.get("state_in"))
        self.emit("branch_start", {"agent": "coordinator", "filter": {"route": pl.route, "company": pl.company, "cutoff": str(pl.cutoff) if pl.cutoff else None}})
        return {"plan": pl}

    def sales(self, s: State) -> dict:
        pl = s["plan"]
        t0 = time.time()
        self.emit("branch_start", {"agent": "sales", "filter": {"route": pl.route}})
        conn = self.conn_factory()
        try:
            tb = Toolbox(conn, None, self.conversation_id)
            ans = None
            busy = None                                              # set when the model's rate limit stopped a general question
            if pl.route == "sql" and config.groq_key() and os.environ.get("SQL_AGENT", "1") != "0":
                self.emit("branch_start", {"agent": "sql", "filter": {"route": "sql"}})
                try:
                    ans = sql_agent.answer(self.ctx, conn, s["question"], tb, pl.cutoff)
                except ag.ProviderLimit as e:
                    busy = e
                    self.emit("partial_failure", {"agent": "sql", "reason": str(e), "retry_after": e.retry_after})
                except Exception as e:                       # any failure falls back to the plain explanation below
                    self.emit("partial_failure", {"agent": "sql", "reason": f"SQL agent unavailable: {str(e)[:120]}", "retry_after": None})
                if ans is not None:
                    self.emit("tool_finish", {"agent": "sql", "tool": "run_sql", "args": {}, "rows": sum(len(t.get("rows", [])) for t in ans.tables if t.get("title") != "Query used"), "ms": int((time.time() - t0) * 1000), "status": "ok"})
            if ans is None:
                ans = builders.build_answer(tb, pl, s["question"])
                if busy:
                    wait = f"in about {int(busy.retry_after) + 1} seconds" if busy.retry_after and busy.retry_after < 120 else "later"
                    ans.direct_answer = f"The AI service has reached its usage limit, so this question could not be looked up. Please ask again {wait}."
            self.ctx.tool_calls += len(tb.events)
            per: dict[str, dict] = {}
            for e in tb.events:
                agent = TOOL_AGENT.get(e.tool, "sales")
                self.emit("tool_finish", {"agent": agent, "tool": e.tool, "args": e.args, "rows": e.rows, "ms": e.ms, "status": e.status})
                d = per.setdefault(agent, {"calls": 0, "rows": 0, "ms": 0}); d["calls"] += 1; d["rows"] += e.rows; d["ms"] += e.ms
        finally:
            conn.close()
        self.emit("headline", {"text": ans.direct_answer})      # verified headline is shown while model agents and the summary are still working
        for evid, ev in ans.evidence.items():
            self.emit("evidence_available", {"id": evid, "file": ev["source_file"], "locator": ev["locator"]})
        total_ms = int((time.time() - t0) * 1000)
        per.setdefault("sales", {"calls": 0, "rows": 0, "ms": 0})
        return {"answer": ans, "branch_status": [
            {"agent": a, "status": "complete", "ms": d["ms"] if a != "sales" else total_ms,
             "detail": f"deterministic tools: {d['calls']} call(s), {d['rows']} row(s)"} for a, d in per.items()]}

    def _has_private_documents(self, conn) -> bool:
        if not self.conversation_id:
            return False
        return conn.execute("select 1 from sources where scope_conversation_id=%s limit 1", (self.conversation_id,)).fetchone() is not None

    def _llm_branch(self, kind: str, task: str, pl, question: str = "") -> dict:
        t0 = time.time()
        self.emit("branch_start", {"agent": kind, "filter": {"task": task[:120], "available_by": str(pl.cutoff) if pl.cutoff else None}})
        if not self.use_llm:
            return {"branch_status": [{"agent": f"{kind} (model agent)", "status": "skipped", "detail": "deterministic mode or no model credentials", "ms": 0}]}
        if self._remaining() < 8:
            self.emit("partial_failure", {"agent": kind, "reason": "run time budget exhausted before this branch started"})
            return {"branch_status": [{"agent": f"{kind} (model agent)", "status": "partial", "detail": "time budget exhausted", "ms": 0}]}
        conn = self.conn_factory()
        try:
            version = cache.corpus_version(conn)
            key = cache.make_key(pl.route, kind, question or task, pl.cutoff, version, config.groq_model())
            private = self._has_private_documents(conn)       # findings may quote this chat's private documents: never share them through the cache
            hit = None if private else cache.get(conn, key)
            if hit:
                for eid, blob in hit.get("registry", {}).items():
                    self.ctx.register(eid, blob)
                self.emit("tool_finish", {"agent": kind, "tool": "agent_cache", "rows": len(hit["claims"]), "ms": 0, "status": "ok", "args": {"hit": "true"}})
                return {"agent_claims": hit["claims"], "branch_status": [{"agent": f"{kind} (model agent)", "status": "complete", "ms": int((time.time() - t0) * 1000),
                        "detail": f"served from cache ({len(hit['claims'])} validated claims, 0 model tokens)", "rejected": []}]}
            tb = Toolbox(conn, pl.cutoff, self.conversation_id)
            f = ag.run_agent(self.ctx, kind, task, tb)
            verdicts = ag.validate_claims(f.claims, self.ctx)
            ok = [v for v in verdicts if v.ok]
            rejected = [{"text": v.claim.text, "notes": v.notes} for v in verdicts if not v.ok]
            claims = [{"agent": kind, "text": v.claim.text, "status": v.status, "evidence": v.claim.evidence_ids, "notes": v.notes} for v in ok]
            if ok and not private:
                reg = {e: self.ctx.registry.get(e, "")[:600] for c in claims for e in c["evidence"]}
                cache.put(conn, key, pl.route, kind, version, {"claims": claims, "registry": reg})
            return {"agent_claims": claims, "branch_status": [{"agent": f"{kind} (model agent)", "status": "complete", "ms": int((time.time() - t0) * 1000),
                    "detail": f"{len(ok)} claims validated, {len(rejected)} rejected", "rejected": rejected}]}
        except ag.ProviderLimit as e:
            self.emit("partial_failure", {"agent": kind, "reason": str(e), "retry_after": e.retry_after})
            return {"branch_status": [{"agent": f"{kind} (model agent)", "status": "partial", "detail": str(e), "ms": int((time.time() - t0) * 1000)}]}
        except Exception as e:   # any agent failure leaves deterministic findings intact
            self.emit("partial_failure", {"agent": kind, "reason": f"{type(e).__name__}: {str(e)[:160]}"})
            return {"branch_status": [{"agent": f"{kind} (model agent)", "status": "partial", "detail": type(e).__name__, "ms": int((time.time() - t0) * 1000)}]}
        finally:
            conn.close()

    def filings(self, s: State) -> dict:
        pl = s["plan"]
        if "filings" not in ROUTE_AGENTS.get(pl.route, ()):
            return {}
        return self._llm_branch("filings", BOLT_TASK if pl.route == "bolt" else FORECAST_TASK if pl.route == "forecast" else TASKS["filings"], pl, s["question"])

    def quality(self, s: State) -> dict:
        pl = s["plan"]
        if "quality" not in ROUTE_AGENTS.get(pl.route, ()):
            return {}
        return self._llm_branch("quality", TASKS["quality"], pl, s["question"])

    def join(self, s: State) -> dict:
        ans: Answer = s["answer"]
        seen = {c.text for c in ans.claims}
        for c in s.get("agent_claims", []):
            if c["text"] in seen:
                continue
            for eid in c["evidence"]:                          # snapshot the agent's cited evidence for reopening later
                ans.evidence.setdefault(eid, {"id": eid, "source_file": eid.split(":")[1].split("@")[0] if ":" in eid else "", "locator": eid.split(":")[-1],
                                              "excerpt": self.ctx.registry.get(eid, "")[:400], "source_version": eid.split(":")[1] if ":" in eid else ""})
            ans.claims.append(Claim(f"[{c['agent']} agent] {c['text']}", c["status"], c["evidence"]))
        statuses = s.get("branch_status", [])
        ans.tables.append({"title": "Agent activity", "branches": statuses,
                           "tool_calls": self.ctx.tool_calls, "llm_calls": self.ctx.llm_calls})
        return {"answer": ans}

    def validate(self, s: State) -> dict:
        """Deterministic claims already resolve to tool evidence; verify every cited id exists in the answer's evidence map."""
        ans: Answer = s["answer"]
        missing = [e for c in ans.claims for e in c.evidence if e not in ans.evidence]
        if missing:
            ans.gaps.append(f"{len(set(missing))} citation(s) could not be resolved and were removed")
            for c in ans.claims:
                c.evidence = [e for e in c.evidence if e in ans.evidence]
                if not c.evidence and c.status in ("measured", "attributed_by_company"):
                    c.status = "unsupported"
        partial = [b for b in s.get("branch_status", []) if b["status"] == "partial"]
        if partial:
            ans.gaps.append("Partial coverage: " + "; ".join(f"{b['agent']} ({b['detail']})" for b in partial))
        return {"answer": ans}

    def build(self):
        g = StateGraph(State)
        for name in ("coordinator", "sales", "filings", "quality", "join", "validate"):
            g.add_node(name, getattr(self, name))
        g.add_edge(START, "coordinator"); g.add_edge("coordinator", "sales")
        g.add_edge("sales", "filings"); g.add_edge("sales", "quality")
        g.add_edge(["filings", "quality"], "join")
        g.add_edge("join", "validate"); g.add_edge("validate", END)
        return g.compile()

    def run(self, question: str, state_in: dict | None = None) -> tuple[Answer, dict]:
        res = followup.resolve(self.ctx, question, state_in, self.use_llm)         # "what about 2024?" becomes a standalone question
        out = self.build().invoke({"question": res.question, "state_in": state_in or {}, "branch_status": [], "agent_claims": [], "notes": []})
        meta = {"route": out["plan"].route, "cutoff": str(out["plan"].cutoff) if out["plan"].cutoff else None,
                "tool_calls": self.ctx.tool_calls, "llm_calls": self.ctx.llm_calls, "tokens": self.ctx.tokens_used, "branches": out.get("branch_status", []),
                "seconds": round(time.time() - self.t0, 1), "mode": "llm" if self.use_llm else "deterministic", "question_used": res.question}
        if res.changed:
            meta["interpreted_as"] = res.question
        return out["answer"], meta
