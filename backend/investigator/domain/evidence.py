"""Deterministic evidence references: ev:{source_version}:{locator}."""
from __future__ import annotations
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Evidence:
    source_file: str          # manifest file name
    source_version: str       # "<file>@<sha256[:12]>"
    locator: str              # p4/r12/c2 | #section-slug | campaign:RECORD_ID
    bbox: tuple[float, float, float, float] | None = None  # x0, top, x1, bottom (PDF points)
    excerpt: str | None = None

    @property
    def id(self) -> str:
        return f"ev:{self.source_version}:{self.locator}"

    def to_dict(self) -> dict:
        d = asdict(self); d["id"] = self.id
        return d


PARSER_VERSIONS = {
    "sales_pdf": "sales-pdf-2", "html": "html-2", "pdf_text": "pdf-text-1", "sec_json": "sec-json-1",
    "recalls": "recalls-1", "notice": "notice-1",
}


def source_version(file: str, sha256: str, parser: str = "") -> str:
    """Evidence-id prefix: <file>@<sha12>.<parser version>; stable until the file or parser changes."""
    return f"{file}@{sha256[:12]}" + (f".{PARSER_VERSIONS[parser]}" if parser else "")
