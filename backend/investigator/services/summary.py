"""Streamed plain-language summary: model-written, token by token, then checked in code against the verified payload."""
from __future__ import annotations
import json, time
from typing import Callable

from investigator.core import config, guardrails, limits
from investigator.agents import factory as ag

MAX_FACT_CHARS = 3200
SKIP_ROUTES = {"refused", "unsupported"}

SYSTEM = (guardrails.UNTRUSTED_NOTE +
          "You write a short summary (3 to 5 sentences, plain English, for a business reader) of an investigation result. "
          "Use ONLY the facts provided. Do not introduce any number, date or name that is not in FACTS. Do not state causes unless FACTS say the company "
          "attributed them. Keep estimates and projections clearly labelled as estimates. Mention the most important limit of the evidence. No bullet lists, no markdown headings.")


def facts_text(payload: dict) -> str:
    lines = [f"HEADLINE: {payload['direct_answer']}"]
    for c in payload.get("claims", [])[:12]:
        lines.append(f"- [{c['status']}] {c['text']}")
    for g in payload.get("gaps", [])[:5]:
        lines.append(f"- LIMIT: {g}")
    return "\n".join(lines)[:MAX_FACT_CHARS]


def allowed_text(payload: dict) -> str:
    """Everything the summary may quote: headline, claims, derived displays, tables, scope."""
    parts = [payload["direct_answer"], json.dumps(payload.get("scope", {}), default=str), json.dumps(payload.get("tables", []), default=str)]
    parts += [c["text"] for c in payload.get("claims", [])]
    parts += [f"{d.get('display','')} {d.get('operation','')} {d.get('result','')}" for d in payload.get("derived", {}).values()]
    parts += payload.get("gaps", [])
    return " ".join(parts)


def stream_summary(payload: dict, route: str, emit: Callable[[str, dict], None], deadline: float | None, use_llm: bool) -> dict:
    """Returns {"text", "source": model|deterministic, "model", "note"}; always safe to persist."""
    fallback = {"text": payload["direct_answer"], "source": "deterministic", "model": None}
    if not use_llm or route in SKIP_ROUTES or not config.groq_key():
        return {**fallback, "note": "model summary not used for this route/mode"}
    model = config.groq_model()
    if limits.is_exhausted(model) and config.groq_fallback_model() and not limits.is_exhausted(config.groq_fallback_model()):
        model = config.groq_fallback_model()
    elif limits.is_exhausted(model):
        return {**fallback, "note": "provider daily quota reached"}
    if deadline and time.monotonic() > deadline - 4:
        return {**fallback, "note": "time budget"}
    if not limits.LLM_SLOT.acquire(timeout=5):
        return {**fallback, "note": "provider busy"}
    try:
        llm = ag._make_llm(model)
        msgs = [("system", SYSTEM), ("user", "FACTS:\n" + facts_text(payload) + "\n\nWrite the summary now.")]
        cb = limits.BudgetCallback(model, deadline, out_reserve=450)
        buf: list[str] = []
        emit("summary_start", {"model": model})
        try:
            for chunk in llm.stream(msgs, config={"callbacks": [cb]}):
                t = chunk.content if isinstance(chunk.content, str) else ""
                if t:
                    buf.append(t); emit("token", {"text": t})
        except Exception as e:                       # budget wait too long, 429, timeout...
            emit("summary_replaced", {"reason": "summary unavailable"})
            return {**fallback, "note": f"summary failed: {type(e).__name__}"}
        text = "".join(buf).strip()
        bad = guardrails.unverified_numbers(text, allowed_text(payload))
        if not text or bad:
            emit("summary_replaced", {"reason": "summary contained figures not in the verified result" if bad else "empty summary"})
            return {**fallback, "note": f"discarded: unverified numbers {sorted(bad)[:5]}" if bad else "empty"}
        emit("summary_final", {"model": model})
        return {"text": text, "source": "model", "model": model}
    finally:
        limits.LLM_SLOT.release()
