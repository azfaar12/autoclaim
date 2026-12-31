"""Turns the spellings in the source files into the graph's things, using reviewed lists only. A spelling that is on no list stays unmatched and is reported."""
from __future__ import annotations
import json, re, unicodedata
from functools import lru_cache
from pathlib import Path

REF = Path(__file__).parent / "reference"


def norm(s: str) -> str:
    """Lower case, no accents or punctuation: 'F-250 SD' and 'f 250 sd' are one spelling."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def slug(s: str) -> str:
    return norm(s).replace(" ", "-")


@lru_cache(maxsize=None)
def reference(name: str) -> dict:
    return json.loads((REF / f"{name}.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _table(name: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, item in reference(name).items():
        for spelling in [item.get("name", key), *item.get("spellings", [])]:
            n = norm(spelling)
            if out.setdefault(n, key) != key:
                raise ValueError(f"{name}: '{spelling}' is listed under both {out[n]} and {key}")
    return out


def lookup(kind: str, spelling: str) -> str | None:
    """The key in reference/<kind>.json for a spelling, or None."""
    return _table(kind).get(norm(spelling))


class Names:
    """Looks names up and remembers what it could not find."""

    def __init__(self):
        self.unmatched: dict[str, dict[str, int]] = {}

    def find(self, kind: str, spelling: str) -> str | None:
        """The key in reference/<kind>.json, or None; a None is counted."""
        key = lookup(kind, spelling)
        if key is None or reference(kind)[key].get("skip"):
            if key is None:
                d = self.unmatched.setdefault(kind, {}); d[spelling] = d.get(spelling, 0) + 1
            return None
        return key
