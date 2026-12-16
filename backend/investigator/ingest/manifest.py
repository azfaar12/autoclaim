"""Manifest loading and SHA-256 verification (runs before any parsing)."""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field
from pathlib import Path
from investigator.core.config import corpus_dir


@dataclass
class FileCheck:
    file: str
    ok: bool
    problems: list[str] = field(default_factory=list)
    sha256: str | None = None
    bytes: int | None = None
    pages: int | None = None


def load_manifest(root: Path | None = None) -> dict:
    root = root or corpus_dir()
    return json.loads((root / "manifest.json").read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pdf_page_count(path: Path) -> int:
    import pdfplumber
    with pdfplumber.open(path) as p:
        return len(p.pages)


def verify(root: Path | None = None, check_pages: bool = True, only: list[str] | None = None) -> list[FileCheck]:
    root = root or corpus_dir()
    out: list[FileCheck] = []
    for e in load_manifest(root)["files"]:
        if only and e["file"] not in only:
            continue
        path = root / e["file"]
        c = FileCheck(e["file"], True)
        if not path.exists():
            c.ok = False; c.problems.append("missing")
            out.append(c); continue
        c.bytes = path.stat().st_size
        if c.bytes != e["bytes"]:
            c.ok = False; c.problems.append(f"size {c.bytes} != {e['bytes']}")
        c.sha256 = sha256_file(path)
        if c.sha256 != e["sha256"]:
            c.ok = False; c.problems.append("sha256 mismatch")
        if check_pages and e.get("pages") and path.suffix == ".pdf":
            c.pages = pdf_page_count(path)
            if c.pages != e["pages"]:
                c.ok = False; c.problems.append(f"pages {c.pages} != {e['pages']}")
        out.append(c)
    return out


def unretrieved(root: Path | None = None) -> list[dict]:
    return load_manifest(root).get("unretrieved", [])
