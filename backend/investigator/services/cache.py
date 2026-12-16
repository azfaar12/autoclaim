"""Cache of validated agent findings so repeated questions cost no provider tokens."""
from __future__ import annotations
import hashlib, json
from datetime import date
from psycopg.types.json import Jsonb

TTL_DAYS = 14


def corpus_version(conn) -> str:
    r = conn.execute("select coalesce(max(id::text), '0') from ingestion_runs where status in ('ok','partial')").fetchone()
    last = conn.execute("select coalesce(max(committed_at)::text,'0') from source_versions where is_current").fetchone()
    return f"{r[0][:8]}:{last[0]}"


def make_key(route: str, agent: str, question: str, cutoff: date | None, version: str, model: str) -> str:
    raw = "|".join([route, agent, " ".join(question.lower().split()), str(cutoff or ""), version, model])
    return hashlib.sha256(raw.encode()).hexdigest()


def get(conn, key: str) -> dict | None:
    r = conn.execute("select findings from agent_cache where key=%s and created_at > now() - make_interval(days => %s)", (key, TTL_DAYS)).fetchone()
    return r[0] if r else None


def put(conn, key: str, route: str, agent: str, version: str, findings: dict) -> None:
    conn.execute("insert into agent_cache (key, route, agent, corpus_version, findings) values (%s,%s,%s,%s,%s) "
                 "on conflict (key) do update set findings=excluded.findings, created_at=now()", (key, route, agent, version, Jsonb(findings)))
    conn.commit()
