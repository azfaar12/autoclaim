"""What the graph may hold: the kinds of things and the links allowed between them. The loader refuses anything that is not listed here."""
from __future__ import annotations
from dataclasses import dataclass

KINDS = {
    "company": "Company", "brand": "Brand", "model": "Model", "plant": "Plant", "place": "Place", "system": "Vehicle system", "recall": "Recall", "investigation": "Investigation",
    "engine": "Engine", "event": "Event", "rule": "Rule",
}


@dataclass(frozen=True)
class Relation:
    name: str
    pairs: tuple[tuple[str, str], ...]              # allowed (from kind, to kind)
    says: str                                       # read from the first thing to the second
    back: str                                       # read from the second thing to the first
    years: bool = False                             # carries the model years it holds for


RELATIONS = {r.name: r for r in (
    Relation("sold_under", (("model", "brand"),), "is sold under", "sells"),
    Relation("belongs_to", (("brand", "company"),), "belongs to", "owns the brand"),
    Relation("variant_of", (("model", "model"),), "is part of", "includes"),
    Relation("builds", (("plant", "model"),), "builds", "is built at", years=True),
    Relation("operates", (("company", "plant"),), "operates", "is operated by"),
    Relation("located_in", (("plant", "place"), ("company", "place")), "is located in", "is the location of"),
    Relation("part_of", (("place", "place"),), "is in", "contains"),
    Relation("affects", (("recall", "model"),), "affects", "was recalled in", years=True),
    Relation("concerns", (("recall", "system"), ("investigation", "system")), "concerns", "is the subject of"),
    Relation("supplied_part_in", (("company", "recall"),), "supplied a part in", "involves a part from"),
    Relation("caused_by", (("recall", "plant"), ("recall", "company")), "names as its cause", "is named as the cause of"),
    Relation("follows", (("recall", "recall"),), "follows up", "was followed up by"),
    Relation("looks_into", (("investigation", "model"),), "looks into", "was investigated in", years=True),
    Relation("led_to", (("investigation", "recall"),), "led to", "came from"),
    Relation("reviewed", (("investigation", "recall"),), "reviewed", "was reviewed in"),
    Relation("has_complaints_about", (("model", "system"),), "has complaints about", "has complaints on", years=True),
    Relation("supplies", (("company", "company"),), "supplies", "buys from"),
    Relation("took_over", (("company", "company"),), "took over", "was taken over by"),
    Relation("uses", (("model", "engine"),), "is offered with", "is used in", years=True),
    Relation("covers_engine", (("recall", "engine"),), "covers vehicles with", "is named in"),
    Relation("affected", (("event", "company"), ("event", "plant"), ("event", "model")), "affected", "was affected by"),
    Relation("involved", (("event", "company"),), "involved", "was involved in"),
    Relation("happened_in", (("event", "place"),), "happened in", "was the place of"),
    Relation("applies_to", (("rule", "place"),), "sets terms for imports from", "is named in"),
    Relation("amends", (("rule", "rule"),), "changes", "was changed by"),
    Relation("carries_out", (("rule", "rule"),), "carries out", "is carried out by"),
)}


def check(relation: str, from_kind: str, to_kind: str) -> None:
    r = RELATIONS.get(relation)
    if r is None or (from_kind, to_kind) not in r.pairs:
        raise ValueError(f"link not allowed by the ontology: {from_kind} {relation} {to_kind}")
