"""Authoritative writer for investigator turns: dedupe, lock, run, persist, stream.

The worker thread owns persistence, so a browser disconnect never loses a finished answer; the SSE generator only relays events.
"""
from __future__ import annotations
import json, logging, queue, threading, time, uuid
from datetime import date
from typing import Callable, Iterator
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from investigator.core import config
from investigator.core.guardrails import redact, screen_question
from investigator.graph import followup
from investigator.graph.runner import Runner
from investigator.services import summary as summ
from investigator.agents.factory import ProviderLimit

SCHEMA_VERSION = 1
LOCK_SECONDS = 90
RUN_STALE_SECONDS = 120
USAGE_LIMIT = int(__import__("os").environ.get("USAGE_LIMIT_PER_HOUR", "30"))

FOLLOWUPS = {
    "sql": ["Why did Ford sell fewer vehicles in the U.S. in Q3 2025?", "When were the most Ford vehicles recalled?", "What can we say about Ford sales over the next two years?"],
    "forecast": ["Why did Ford sell fewer vehicles in the U.S. in Q3 2025?", "What data is not in the corpus for Ford and GM sales?"],
    "ford_sequential": ["Looking at the last 5 years, what can we say about the next 2 years of car sales for Ford?", "Which three model lines contributed most to that sequential decline? Did any models offset it?", "Did GM's U.S. deliveries also fall from Q2 to Q3 2025?"],
    "ford_models": ["Investigate the F-Series decline. Was there a delivery hold that could explain it?"],
    "delivery_hold": ["Exactly how many F-Series sales did Ford lose because of that nine-vehicle program?", "As of October 1, 2025, what public evidence did we have about Ford's Q3 sales? What did the earnings filing add later?"],
    "gm_peer": ["How much did GM accrue when it expanded the Bolt recall in 2021, and what reimbursement did it recognize?"],
    "bolt": ["Did GM's U.S. deliveries also fall from Q2 to Q3 2025?"],
    "lost_sales": ["Why did Ford sell fewer vehicles in the U.S. in Q3 2025?"],
    "cutoff_sales": ["Investigate the F-Series decline. Was there a delivery hold that could explain it?"],
    "coverage": ["Why did Ford sell fewer vehicles in the U.S. in Q3 2025?"],
    "unsupported": ["Why did Ford sell fewer vehicles in the U.S. in Q3 2025?", "When were the most Ford vehicles recalled?", "What can we say about Ford sales over the next two years?"],
}


log = logging.getLogger(__name__)


class NotFound(Exception): ...
class Busy(Exception): ...


class InvestigationService:
    def __init__(self, conn_factory: Callable, mode: str | None = None):
        self.conn_factory = conn_factory
        self.mode = mode or __import__("os").environ.get("INVESTIGATOR_MODE", "auto")

    # ---------- helpers ----------
    def _enrich_evidence(self, conn, evidence: dict) -> dict:
        files = {v.get("source_file") for v in evidence.values()}
        meta = {}
        with conn.cursor(row_factory=dict_row) as c:
            c.execute("select id, file, url, doc_type, publication_date, publication_provenance, accession, reporting_period from sources where file = any(%s)", (list(files),))
            for r in c.fetchall():
                meta[r["file"]] = r
        out = {}
        for k, v in evidence.items():
            m = meta.get(v.get("source_file"))
            v = dict(v)
            if m:
                v.update(source_id=str(m["id"]), publisher_url=m["url"], doc_type=m["doc_type"], accession=m["accession"],
                         publication_date=str(m["publication_date"]) if m["publication_date"] else None, publication_provenance=m["publication_provenance"])
            out[k] = v
        return out

    def _bump_usage(self, conn, user_id) -> tuple[bool, int]:
        with conn.cursor() as c:
            c.execute("insert into usage_counters (user_id, window_start, runs) values (%s, date_trunc('hour', now()), 0) on conflict do nothing", (user_id,))
            c.execute("select runs from usage_counters where user_id=%s and window_start=date_trunc('hour', now()) for update", (user_id,))
            runs = c.fetchone()[0]
            if runs >= USAGE_LIMIT:
                c.execute("select extract(epoch from (date_trunc('hour', now()) + interval '1 hour' - now()))")
                return False, int(c.fetchone()[0])
            c.execute("update usage_counters set runs = runs + 1 where user_id=%s and window_start=date_trunc('hour', now())", (user_id,))
        return True, 0

    # ---------- public API ----------
    def load_conversation_messages(self, user_id, conversation_id) -> list[dict]:
        with self.conn_factory() as conn, conn.cursor(row_factory=dict_row) as c:
            c.execute("select id from conversations where id=%s and owner_id=%s", (conversation_id, user_id))
            if not c.fetchone():
                raise NotFound()
            c.execute("select id, role, content, status, error_kind, payload, payload_version, followups, request_id, reply_to, created_at from messages where conversation_id=%s order by created_at", (conversation_id,))
            return c.fetchall()

    def stream(self, user_id: str, conversation_id: str, request_id: str, message: str, retry: bool = False, filters: dict | None = None) -> Iterator[tuple[str, dict]]:
        q: queue.Queue = queue.Queue()
        conn = self.conn_factory()
        conn.autocommit = True
        try:
            with conn.cursor(row_factory=dict_row) as c:
                c.execute("select id, title, saved_filters from conversations where id=%s and owner_id=%s", (conversation_id, user_id))
                conv = c.fetchone()
                if not conv:
                    raise NotFound()
                c.execute("select r.*, m.id as ans_id from investigation_runs r left join messages m on m.id = r.answer_message_id where r.conversation_id=%s and r.request_id=%s", (conversation_id, request_id))
                run = c.fetchone()
                if run and run["status"] in ("complete", "partial"):
                    c.execute("select content, payload, followups from messages where id=%s", (run["answer_message_id"],))
                    m = c.fetchone()
                    conn.close()
                    return self._replay(m, run, conversation_id)
                if run and run["status"] == "running":
                    c.execute("select extract(epoch from (now() - %s))", (run["started_at"],))
                    age = c.fetchone()["extract"]
                    if age < RUN_STALE_SECONDS:
                        raise Busy()
                if run and run["status"] == "failed" and not retry:
                    conn.close()
                    return iter([("error", {"kind": "provider", "message": run["error"] or "The previous attempt failed. Retry to run it again."}), ("done", {"run_id": str(run["id"]), "status": "failed"})])
                c.execute("update conversations set run_lock_until = now() + make_interval(secs => %s) where id=%s and owner_id=%s and (run_lock_until is null or run_lock_until < now())",
                          (LOCK_SECONDS, conversation_id, user_id))
                if c.rowcount != 1 and not (run and run["status"] in ("running", "failed")):
                    raise Busy()
                allowed, retry_after = self._bump_usage(conn, user_id)
                if not allowed:
                    self._release(conn, conversation_id, user_id)
                    conn.close()
                    return iter([("error", {"kind": "usage_limit", "message": "Hourly question limit reached.", "retry_after": retry_after})])
                # user message (idempotent per request id)
                c.execute("select id from messages where conversation_id=%s and request_id=%s", (conversation_id, request_id))
                um = c.fetchone()
                if not um:
                    c.execute("insert into messages (conversation_id, role, content, request_id, status) values (%s,'user',%s,%s,'complete') returning id", (conversation_id, message, request_id))
                    um = c.fetchone()
                if run:
                    run_id = run["id"]
                    c.execute("update investigation_runs set status='running', error=null, started_at=now(), finished_at=null where id=%s", (run_id,))
                else:
                    c.execute("insert into investigation_runs (conversation_id, owner_id, request_id, question, user_message_id, state, mode, model_id) values (%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                              (conversation_id, user_id, request_id, message, um["id"], Jsonb(filters or {}), "deterministic", config.groq_model()))
                    run_id = c.fetchone()["id"]
                c.execute("select id from messages where reply_to=%s", (um["id"],))
                am = c.fetchone()
                if am:
                    c.execute("update messages set status='streaming', error_kind=null, error_detail=null where id=%s", (am["id"],))
                    ans_id = am["id"]
                else:
                    c.execute("insert into messages (conversation_id, role, content, status, reply_to) values (%s,'assistant','','streaming',%s) returning id", (conversation_id, um["id"]))
                    ans_id = c.fetchone()["id"]
        except Exception:
            conn.close()
            raise
        t = threading.Thread(target=self._worker, args=(conn, q, user_id, conversation_id, run_id, ans_id, message, conv, filters or {}), daemon=True)
        t.start()
        return self._relay(q)

    @staticmethod
    def _relay(q: queue.Queue) -> Iterator[tuple[str, dict]]:
        while True:
            try:
                item = q.get(timeout=10)
            except queue.Empty:
                yield ("ping", {})
                continue
            if item is None:
                return
            yield item

    def _replay(self, m, run, conversation_id) -> Iterator[tuple[str, dict]]:
        payload = m["payload"] or {}
        return iter([("answer_ready", {"run_id": str(run["id"]), "message_id": str(run["answer_message_id"]), "payload": payload, "replayed": True}),
                     ("done", {"run_id": str(run["id"]), "status": run["status"], "replayed": True})])

    def _release(self, conn, conversation_id, user_id):
        with conn.cursor() as c:
            c.execute("update conversations set run_lock_until=null where id=%s and owner_id=%s", (conversation_id, user_id))

    # ---------- worker (owns persistence) ----------
    def _worker(self, conn, q, user_id, conversation_id, run_id, ans_id, message, conv, filters):
        events: list[tuple[str, dict]] = []
        seq = {"n": 0}

        def emit(name, data):
            seq["n"] += 1
            events.append((name, {**data, "seq": seq["n"]}))
            q.put((name, {**data, "seq": seq["n"], "run_id": str(run_id)}))

        t0 = time.time()
        try:
            state_in = (conv["saved_filters"] or {}).get("investigator", {}) if isinstance(conv["saved_filters"], dict) else {}
            state_in.update({k: v for k, v in filters.items() if v and k != "turns"})   # the remembered turns are written by the server only
            with self.conn_factory() as _c:
                state_in["has_documents"] = _c.execute("select 1 from sources where scope_conversation_id=%s limit 1", (conversation_id,)).fetchone() is not None
            runner = Runner(self.conn_factory, emit, self.mode, conversation_id=str(conversation_id))
            ans, meta = runner.run(message, state_in)
            payload_for_summary = {"question": meta.get("question_used", message), "sections": ans.sections, "direct_answer": ans.direct_answer, "claims": [{"text": c.text, "status": c.status} for c in ans.claims],
                                   "gaps": ans.gaps, "scope": ans.scope, "tables": ans.tables, "derived": {k: v.__dict__ for k, v in ans.derived.items()}}
            summary = summ.stream_summary(payload_for_summary, meta["route"], emit, runner.ctx.deadline, runner.use_llm)
            with conn.cursor() as c:
                with conn.transaction():
                    evidence = self._enrich_evidence(conn, ans.evidence)
                    ans.evidence = evidence
                    payload = {"schema_version": SCHEMA_VERSION, "kind": "investigation", **ans.to_dict(), "summary": summary, "meta": meta}
                    followups = FOLLOWUPS.get(meta["route"], [])
                    status = "partial" if any(b["status"] == "partial" for b in meta["branches"]) else "complete"
                    c.execute("update messages set content=%s, payload=%s, payload_version=%s, followups=%s, status='complete', error_kind=null, error_detail=null where id=%s",
                              (summary["text"], Jsonb(payload), SCHEMA_VERSION, followups, ans_id))
                    c.execute("delete from answer_snapshots where run_id=%s", (run_id,))
                    c.execute("insert into answer_snapshots (run_id, message_id, schema_version, answer, evidence) values (%s,%s,%s,%s,%s)",
                              (run_id, ans_id, SCHEMA_VERSION, Jsonb({k: v for k, v in payload.items() if k != "evidence"}), Jsonb(evidence)))
                    c.execute("delete from run_events where run_id=%s", (run_id,))
                    c.executemany("insert into run_events (run_id, seq, event, data) values (%s,%s,%s,%s)",
                                  [(run_id, i, name, Jsonb(data)) for i, (name, data) in enumerate(events, 1)])
                    new_state = {"cutoff": meta["cutoff"], "last_route": meta["route"], "last_run_id": str(run_id),
                                 "turns": followup.remember(state_in, meta.get("question_used", message), summary["text"], meta["route"])}
                    c.execute("update investigation_runs set status=%s, state=%s, mode=%s, tool_calls=%s, llm_calls=%s, answer_message_id=%s, finished_at=now() where id=%s",
                              (status, Jsonb(new_state), meta["mode"], meta["tool_calls"], meta["llm_calls"], ans_id, run_id))
                    new_filters = dict(conv["saved_filters"] or {}) if isinstance(conv["saved_filters"], dict) else {}
                    new_filters["investigator"] = new_state
                    c.execute("update conversations set saved_filters=%s, updated_at=now(), run_lock_until=null, kind='investigator', title=case when title='New chat' then left(%s, 60) else title end where id=%s and owner_id=%s",
                              (Jsonb(new_filters), message, conversation_id, user_id))
            # persisted: only now signal success
            q.put(("answer_ready", {"run_id": str(run_id), "message_id": str(ans_id), "payload": payload}))
            q.put(("done", {"run_id": str(run_id), "status": status, "seconds": round(time.time() - t0, 1)}))
        except Exception as e:
            log.exception("investigation run failed")
            kind = "rate_limit" if isinstance(e, ProviderLimit) else "data"
            msg = "The investigation could not be completed. Your question is saved; retry to run it again."
            try:
                with conn.cursor() as c:
                    c.execute("update messages set status='failed', error_kind=%s, error_detail=%s where id=%s", (kind, Jsonb({"message": msg, "detail": redact(str(e), 200)}), ans_id))
                    c.execute("update investigation_runs set status='failed', error=%s, finished_at=now() where id=%s", (redact(str(e), 300), run_id))
                    self._release(conn, conversation_id, user_id)
            except Exception:
                log.exception("could not record the failure")
            q.put(("error", {"kind": kind, "message": msg, "run_id": str(run_id)}))
            q.put(("done", {"run_id": str(run_id), "status": "failed"}))
        finally:
            q.put(None)
            try:
                conn.close()
            except Exception:
                pass
