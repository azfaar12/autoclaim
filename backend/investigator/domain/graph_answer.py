"""Turns what the knowledge graph found into an answer with evidence. The graph itself knows nothing about answers."""
from __future__ import annotations
from datetime import date

from investigator.domain.answers import Answer, Claim
from investigator.domain.evidence import Evidence, source_version


def _evidence(a: Answer, s: dict, text: str) -> str:
    src = s["source"]
    where = " ".join((s.get("locator") or "record").split())
    eid = a.ev(Evidence(src["id"], source_version(src["id"], src["sha256"], "graph"), where, None, " ".join((s.get("quote") or text).split())[:400]))
    a.evidence[eid].update(title=src["title"], publisher=src["publisher"], publisher_url=src["url"], publication_date=src["published"])
    return eid


def build(question: str, found: dict, cutoff: date | None) -> Answer:
    a = Answer(question, found["headline"], {"company": "Ford", "cutoff": str(cutoff) if cutoff else None})
    for f in found["findings"]:
        a.claims.append(Claim(f["text"], f["status"], list(dict.fromkeys(_evidence(a, s, f["text"]) for s in f["sources"]))))
    a.tables, a.gaps = list(found["tables"]), list(found["notes"])
    return a
