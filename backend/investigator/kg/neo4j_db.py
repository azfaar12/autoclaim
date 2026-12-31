"""The only file that talks to Neo4j (AuraDB Free). Reads run in managed read transactions with a timeout and a row cap; only the loader writes.

AuraDB Free has a single admin user, so a read-only database user is not possible there: the read transaction is what stops a chatbot query
from writing (the server refuses writes in it). Model-written Cypher goes through `read_model`, which first asks the database for the query's
plan (EXPLAIN, as Neo4j's read-only MCP tool does): only a read, with no LOAD CSV and no procedure calls, which are the ways a read could
reach outside the database.
Settings: NEO4J_URI, NEO4J_USERNAME (or NEO4J_USER), NEO4J_PASSWORD, and optionally NEO4J_DATABASE. The password never reaches logs or errors.
"""
from __future__ import annotations
import logging, os, threading, time
from itertools import islice

log = logging.getLogger(__name__)
READ_TIMEOUT_S = 10
MAX_ROWS = 2000
_lock = threading.Lock()
_driver = None
_seen: tuple[float, dict | None] = (0.0, None)          # (checked at, the Meta node), so availability is not asked on every question
SEEN_FOR_S = 30


def configured() -> bool:
    return bool(os.environ.get("NEO4J_URI") and _user() and os.environ.get("NEO4J_PASSWORD"))


def _user() -> str | None:
    return os.environ.get("NEO4J_USERNAME") or os.environ.get("NEO4J_USER")


def _database() -> str | None:
    return os.environ.get("NEO4J_DATABASE") or None


def driver():
    global _driver
    if _driver is None:
        with _lock:
            if _driver is None:
                from neo4j import GraphDatabase
                _driver = GraphDatabase.driver(os.environ["NEO4J_URI"], auth=(_user(), os.environ["NEO4J_PASSWORD"]),
                                               connection_timeout=5, connection_acquisition_timeout=10, max_connection_lifetime=1800, liveness_check_timeout=60,
                                               notifications_min_severity="OFF")      # e.g. a relation type with no rows yet is not a problem
    return _driver


def close() -> None:
    global _driver
    with _lock:
        if _driver is not None:
            _driver.close()
            _driver = None


def native(v):
    """Neo4j values as plain Python: dates and times to datetime types, lists and maps walked."""
    if isinstance(v, list):
        return [native(x) for x in v]
    if isinstance(v, dict):
        return {k: native(x) for k, x in v.items()}
    to = getattr(v, "to_native", None)
    return to() if callable(to) else v


class SafeError(RuntimeError):
    """A Neo4j failure with the password taken out of its message."""


def _safe(e: Exception) -> SafeError:
    msg = str(e)
    for secret in (os.environ.get("NEO4J_PASSWORD"),):
        if secret:
            msg = msg.replace(secret, "<redacted>")
    return SafeError(f"{type(e).__name__}: {msg[:300]}")


def read(cypher: str, params: dict | None = None, limit: int = MAX_ROWS, timeout: float = READ_TIMEOUT_S) -> list[dict]:
    """Rows as dicts, at most `limit`. A managed read transaction: the server refuses any write in it."""
    from neo4j import READ_ACCESS, unit_of_work

    @unit_of_work(timeout=timeout)
    def work(tx):
        res = tx.run(cypher, params or {})
        rows = [native(r.data()) for r in islice(res, limit)]
        res.consume()
        return rows
    try:
        with driver().session(database=_database(), default_access_mode=READ_ACCESS) as s:
            return s.execute_read(work)
    except Exception as e:
        raise _safe(e) from None


class CypherRejected(ValueError):
    """A model-written query the database's own plan shows is not a plain read."""


def _operators(plan: dict | None):
    if plan:
        yield str(plan.get("operatorType") or plan.get("operator_type") or "").split("@")[0]
        for child in plan.get("children") or []:
            yield from _operators(child)


def read_model(cypher: str, limit: int = 50, timeout: float = READ_TIMEOUT_S) -> list[dict]:
    """A model-written query: planned first (EXPLAIN runs nothing), refused unless it only reads and neither loads files nor calls procedures,
    then run by `read` (read transaction, timeout, at most `limit` rows)."""
    from neo4j import READ_ACCESS, unit_of_work

    @unit_of_work(timeout=timeout)
    def plan(tx):
        return tx.run("EXPLAIN " + cypher).consume()
    try:
        with driver().session(database=_database(), default_access_mode=READ_ACCESS) as s:
            summary = s.execute_read(plan)
    except Exception as e:
        raise _safe(e) from None
    ops = set(_operators(summary.plan))
    if summary.query_type != "r":
        raise CypherRejected("only a query that reads is allowed")
    if bad := sorted(o for o in ops if o == "LoadCSV" or o.startswith("ProcedureCall")):
        raise CypherRejected(f"{bad[0]} is not allowed: the query may only read the graph")
    return read(cypher, limit=limit, timeout=timeout)


def write(cypher: str, params: dict | None = None) -> None:
    """For the loader only: one managed write transaction."""
    try:
        with driver().session(database=_database()) as s:
            s.execute_write(lambda tx: tx.run(cypher, params or {}).consume())
    except Exception as e:
        raise _safe(e) from None


def run(cypher: str, params: dict | None = None) -> None:
    """For the loader only: an auto-commit statement (needed for CALL { … } IN TRANSACTIONS and schema changes)."""
    try:
        with driver().session(database=_database()) as s:
            s.run(cypher, params or {}).consume()
    except Exception as e:
        raise _safe(e) from None


def meta(fresh: bool = False) -> dict | None:
    """The Meta node ({loading, loaded_at, counts}), or None when Neo4j is not configured, unreachable (a paused AuraDB) or never loaded."""
    global _seen
    at, got = _seen
    if not fresh and time.time() - at < SEEN_FOR_S:
        return got
    got = None
    if configured():
        try:
            rows = read("MATCH (m:Meta {id: 'graph'}) RETURN m.loading AS loading, toString(m.loaded_at) AS loaded_at, m.counts AS counts", timeout=5)
            got = rows[0] if rows else None
        except Exception as e:
            log.warning("neo4j unavailable: %s", type(e).__name__)
    _seen = (time.time(), got)
    return got


def available() -> bool:
    """Configured, reachable, loaded and not being reloaded."""
    m = meta()
    return bool(m) and not m.get("loading") and bool(m.get("loaded_at"))


def forget() -> None:
    """Drop the remembered availability (after a load, and in tests)."""
    global _seen
    _seen = (0.0, None)
