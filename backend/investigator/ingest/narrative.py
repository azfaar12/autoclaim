"""Narrative passages: HTML blocks (SEC filings) and PDF pages (bulletins)."""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path
from lxml import html as lh
import pdfplumber

from investigator.core.config import corpus_dir
from investigator.domain.evidence import Evidence, source_version
from investigator.ingest.manifest import load_manifest

BLOCK_TAGS = {"p", "div", "li", "td", "th", "h1", "h2", "h3", "h4", "tr"}


@dataclass
class Passage:
    file: str
    sv: str
    locator: str          # b{n} for HTML blocks, p{n} for PDF pages
    text: str
    page: int | None = None
    section: str | None = None
    kind: str = "paragraph"

    def evidence(self, excerpt: str | None = None) -> Evidence:
        return Evidence(self.file, self.sv, self.locator, None, excerpt or self.text[:300])


def _entry(file: str, root: Path) -> dict:
    return next(e for e in load_manifest(root)["files"] if e["file"] == file)


def _clean(s: str) -> str:
    s = s.replace("\xa0", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip()


SECTION_RX = re.compile(r"^(PART\s+[IV]+\b|Item\s+\d+[A-C]?\.|NOTE\s+\d+\b|Note\s+\d+\b)", re.I)


def html_blocks(file: str, root: Path | None = None) -> list[Passage]:
    """Document-order passages: leaf paragraphs and whole table rows; locator b{n}; section tracked from Item/Note headings."""
    root = root or corpus_dir()
    sv = source_version(file, _entry(file, root)["sha256"], "html")
    tree = lh.fromstring((root / file).read_bytes())
    out: list[Passage] = []
    state = {"section": None}

    def emit(text: str, kind: str):
        if len(text) < 2:
            return
        if kind == "paragraph" and len(text) < 160 and SECTION_RX.match(text):
            state["section"] = text[:120]
        p = Passage(file, sv, f"b{len(out)}", text)
        p.section = state["section"]; p.kind = kind
        out.append(p)

    def walk(el):
        if not isinstance(el.tag, str):
            return
        tag = el.tag.lower()
        if tag.startswith("ix:header") or tag in ("script", "style"):
            return
        if tag == "tr":
            cells = [_clean(c.text_content()) for c in el if isinstance(c.tag, str) and c.tag.lower() in ("td", "th")]
            emit(" | ".join(c for c in cells if c), "table_row")
            return
        if tag in BLOCK_TAGS and not any(isinstance(d.tag, str) and d.tag.lower() in BLOCK_TAGS | {"table"} for d in el.iterdescendants()):
            emit(_clean(el.text_content()), "paragraph")
            return
        for c in el:
            walk(c)

    walk(tree)
    return out


def pdf_pages(file: str, root: Path | None = None) -> list[Passage]:
    root = root or corpus_dir()
    sv = source_version(file, _entry(file, root)["sha256"], "pdf_text")
    out = []
    if _entry(file, root).get("upload"):
        # user-added documents (annual reports etc.) are often chart-heavy: pdfplumber needs ~1 s/page, pdfium reads the text layer of 200+ pages in ~1 s
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(root / file))
        try:
            for i in range(len(pdf)):
                txt = pdf[i].get_textpage().get_text_range().replace("\r\n", "\n").replace("\x00", "")
                out.append(Passage(file, sv, f"p{i + 1}", txt, page=i + 1))
        finally:
            pdf.close()
        return out
    with pdfplumber.open(root / file) as pdf:
        for i, pg in enumerate(pdf.pages):
            out.append(Passage(file, sv, f"p{i + 1}", pg.extract_text() or "", page=i + 1))
    return out


def find(passages: list[Passage], pattern: str, flags=re.I) -> list[Passage]:
    rx = re.compile(pattern, flags)
    return [p for p in passages if rx.search(p.text)]
