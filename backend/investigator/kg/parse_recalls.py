"""Reads a Part 573 recall report (the manufacturer's own account of a recall). NHTSA has used two layouts since 2021; both are read here.

The text is data from outside: it is cut into named fields and never interpreted as anything else. "NR" (not reported) becomes None.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

# Lines the page breaks put in the middle of a sentence.
FURNITURE = re.compile(r"^(?:Part 573 Safety Recall Report\b.*|The information contained in this report was submitted.*|Page \d+ of \d+|OMB Control No\..*|U\.S\. Department|of Transportation|National Highway|Traffic Safety|Administration)$")


@dataclass
class Report:
    supplier: str | None = None
    supplier_country: str | None = None
    supplier_city: str | None = None
    parts: list[tuple[str, str | None]] = field(default_factory=list)      # (name, part number)
    cause: str | None = None
    defect: str | None = None
    chronology: str | None = None
    related: list[str] = field(default_factory=list)                       # earlier NHTSA recall numbers the report names
    ford_number: str | None = None
    potential: int | None = None


def _clean(text: str) -> str:
    return "\n".join(ln.strip() for ln in text.replace("\r", "").split("\n") if not FURNITURE.match(ln.strip()))


def _between(t: str, start: str, *ends: str) -> str | None:
    m = re.search(start, t)
    if not m:
        return None
    rest = t[m.end():]
    stops = [x.start() for e in ends if (x := re.search(e, rest))]
    s = " ".join((rest[:min(stops)] if stops else rest).split())
    return s if s and s.strip(" .").upper() not in ("NR", "NOT REPORTED", "N/A", "NONE") else None


def _name(v: str | None) -> str | None:
    v = " ".join((v or "").split())
    return None if not v or v.upper() in ("NR", "N/A", "NOT REPORTED", "UNKNOWN") or v.lower().startswith("address") else v


def campaign_number(raw: str) -> str:
    """'24V-031' or '24V031' as NHTSA stores it: '24V031000'."""
    m = re.fullmatch(r"(\d{2})\s*([A-Z])\s*-?\s*(\d{3})(?:000)?", raw.strip())
    return f"{m.group(1)}{m.group(2)}{m.group(3)}000" if m else raw


def parse(text: str, own: str = "") -> Report:
    t = _clean(text)
    r = Report()
    block = _between_raw(t, r"(?m)^Component Manufacturer\s*:?\s*$", r"(?m)^Involved Components", r"(?m)^Chronology") or ""
    r.supplier = _name((m := re.search(r"(?m)^Name\s*:[ \t]*(.*)$", block)) and m.group(1))
    if r.supplier:
        r.supplier_country = _name((m := re.search(r"(?m)^Country\s*:[ \t]*(.*)$", block)) and m.group(1))
        addr = re.search(r"(?ms)^Address\s*:(.*?)^Country", block)
        last = [ln for ln in (addr.group(1).split("\n") if addr else []) if ln.strip()]
        r.supplier_city = _name(last[-1]) if len(last) > 1 else None
    comps = _between_raw(t, r"(?m)^Involved Components\s*:?\s*$", r"(?m)^Supplier Identification", r"(?m)^Chronology") or ""
    for m in re.finditer(r"(?ms)^Component Name \d+\s*:(.*?)(?=^Component Description|^Component Part Number)(.*?)(?=^Component Name \d+|\Z)", comps):
        name = _name(m.group(1)); no = re.search(r"(?m)^Component Part Number\s*:[ \t]*(.*)$", m.group(2))
        if name:
            r.parts.append((name, _name(no and no.group(1))))
    r.cause = _between(t, r"Description of the [Cc]ause\s*:", r"Identification of [Aa]ny [Ww]arning")
    r.defect = _between(t, r"Description of the\s+(?:[Dd]efect or noncompliance|Defect|Noncompliance)\s*:", r"(?m)^FMVSS")
    r.chronology = _between(t, r"(?m)^Chronology\s*:?", r"(?m)^Related NHTSA Recall Number", r"(?m)^Description of Remedy")
    rel = _between(t, r"Related NHTSA Recall Number\s*:", r"(?m)^Description of Remedy") or ""
    r.related = [n for n in dict.fromkeys(campaign_number(x) for x in re.findall(r"\b\d{2}[VE]-?\d{3}(?:000)?\b", rel)) if n != own]
    r.ford_number = _name((m := re.search(r"(?m)^Manufacturer Recall No\.\s*:[ \t]*(.*)$", t)) and m.group(1))
    m = re.search(r"(?mi)^(?:Total )?number of potentially involved\s*:[ \t]*([\d,]+)", t)
    r.potential = int(m.group(1).replace(",", "")) if m else None
    return r


def _between_raw(t: str, start: str, *ends: str) -> str | None:
    m = re.search(start, t)
    if not m:
        return None
    rest = t[m.end():]
    stops = [x.start() for e in ends if (x := re.search(e, rest))]
    return rest[:min(stops)] if stops else rest
