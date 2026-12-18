"""Streamed plain-language summary: model-written, token by token, then checked in code against the verified payload."""
from __future__ import annotations
import json, re, time
from typing import Callable

from investigator.core import config, guardrails, limits
from investigator.agents import factory as ag

MAX_FACT_CHARS = 3200
SUMMARY_CAUSAL = re.compile(r"\b(because|caused|due to|led to|resulted in|driven by|drove|as a result|owing to|attributable to|contribut\w*|fuel(?:l)?ed|boost(?:ed|ing)?|thanks to|key driver|driver of|responsible for|helped)\b", re.I)
SKIP_ROUTES = {"refused", "unsupported"}

SYSTEM = (guardrails.UNTRUSTED_NOTE +
          "You write a short summary (3 to 5 sentences, plain English, for a business reader) of an investigation result. "
          "Answer the QUESTION directly in the first sentence. Use ONLY the facts provided. Never say that one thing contributed to, drove, boosted or caused another; just report the figures side by side.  Do not introduce any number, date or name that is not in FACTS. Do not state causes unless FACTS say the company "
          "attributed them. Keep estimates and projections clearly labelled as estimates. Mention the most important limit of the evidence. No bullet lists, no markdown headings.")


GENERAL_SYSTEM = (guardrails.UNTRUSTED_NOTE +
                  "Answer the QUESTION in 2 to 5 plain sentences for a business reader, starting with the answer itself. FACTS holds rows looked up for this question "
                  "and quotes from company filings. Use only FACTS. Copy figures exactly: never calculate, add up or round. Attribute anything from a filing to the company and its date. "
                  "If FACTS answer only part of the question, say which part is missing. Do not state a cause unless a quote states it. "
                  "Do not mention queries, tables, rows or databases. No bullet lists, no markdown.")
MAX_GENERAL_CHARS = 6500


def general_facts(payload: dict) -> str:
    lines = []
    for t in payload.get("tables", []):
        if t.get("title") != "Query used" and t.get("rows"):
            lines.append(f"ROWS ({t['title']}), {len(t['rows'])} in total:")
            lines += ["; ".join(f"{k}={v}" for k, v in r.items())[:400] for r in t["rows"][:30]]
    lines += [f"- FILING: {c['text']}" for c in payload.get("claims", []) if c["status"] == "attributed_by_company"]
    return "\n".join(lines)[:MAX_GENERAL_CHARS]


def facts_text(payload: dict) -> str:
    lines = [f"HEADLINE: {payload['direct_answer']}"]
    for sct in payload.get("sections", []):
        lines.append(f"{sct['heading'].upper()}: {sct['text']}")
    for c in payload.get("claims", [])[:12]:
        lines.append(f"- [{c['status']}] {c['text']}")
    for g in payload.get("gaps", [])[:5]:
        lines.append(f"- LIMIT: {g}")
    return "\n".join(lines)[:MAX_FACT_CHARS]


def allowed_text(payload: dict) -> str:
    """Everything the summary may quote: headline, claims, derived displays, tables, scope."""
    parts = [payload["direct_answer"], " ".join(s["text"] for s in payload.get("sections", [])), json.dumps(payload.get("scope", {}), default=str), json.dumps(payload.get("tables", []), default=str)]
    parts += [c["text"] for c in payload.get("claims", [])]
    parts += [f"{d.get('display','')} {d.get('operation','')} {d.get('result','')}" for d in payload.get("derived", {}).values()]
    parts += payload.get("gaps", [])
    return " ".join(parts)


def stream_summary(payload: dict, route: str, emit: Callable[[str, dict], None], deadline: float | None, use_llm: bool) -> dict:
    """Returns {"text", "source": model|deterministic, "model", "note"}; always safe to persist."""
    fallback = {"text": payload["direct_answer"], "source": "deterministic", "model": None}
    if not use_llm or route in SKIP_ROUTES or not config.groq_key():
        return {**fallback, "note": "model summary not used for this route/mode"}
    general = route == "sql"
    facts = general_facts(payload) if general else facts_text(payload)
    if not facts:
        return {**fallback, "note": "nothing retrieved to summarise"}
    chain = [m for m in config.groq_chain() if not limits.is_exhausted(m)]
    if not chain:
        return {**fallback, "note": "provider daily quota reached"}
    if deadline and time.monotonic() > deadline - 4:
        return {**fallback, "note": "time budget"}
    if not limits.LLM_SLOT.acquire(timeout=5):
        return {**fallback, "note": "provider busy"}
    try:
        msgs = [("system", GENERAL_SYSTEM if general else SYSTEM), ("user", "QUESTION: " + payload.get("question", "") + "\n\nFACTS:\n" + facts + "\n\nWrite the summary now.")]
        buf: list[str] = []
        model = chain[0]
        for model in chain:                           # next model when one is out of quota or failing before it wrote anything
            llm = ag._make_llm(model)
            cb = limits.BudgetCallback(model, deadline, out_reserve=450)
            buf = []
            emit("summary_start", {"model": model})
            try:
                for chunk in llm.stream(msgs, config={"callbacks": [cb]}):
                    t = chunk.content if isinstance(chunk.content, str) else ""
                    if t:
                        buf.append(t); emit("token", {"text": t})
                break
            except Exception as e:                   # budget wait too long, 429, timeout...
                try:
                    import groq
                    if isinstance(e, groq.RateLimitError) and limits.is_daily_limit(str(e)):
                        limits.mark_exhausted(model, str(e))
                except Exception:
                    pass
                if buf or model == chain[-1] or (deadline and time.monotonic() > deadline - 6):
                    emit("summary_replaced", {"reason": "summary unavailable"})
                    return {**fallback, "note": f"summary failed: {type(e).__name__}"}
                emit("summary_replaced", {"reason": "trying another model"})
        text = "".join(buf).strip()
        bad = guardrails.unverified_numbers(text, allowed_text(payload), payload.get("question", ""))
        unsupported_cause = bool(SUMMARY_CAUSAL.search(text)) and not SUMMARY_CAUSAL.search(allowed_text(payload))
        if unsupported_cause:
            emit("summary_replaced", {"reason": "summary stated a cause or contribution that the facts do not"})
            return {**fallback, "note": "discarded: unsupported causal wording"}
        if not text or bad:
            emit("summary_replaced", {"reason": "summary contained figures not in the verified result" if bad else "empty summary"})
            return {**fallback, "note": f"discarded: unverified numbers {sorted(bad)[:5]}" if bad else "empty"}
        emit("summary_final", {"model": model})
        return {"text": text, "source": "model", "model": model}
    finally:
        limits.LLM_SLOT.release()
