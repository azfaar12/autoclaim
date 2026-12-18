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


UPLOADS = "manifest.uploads.json"


def _chat_entry(e: dict) -> bool:
    return bool((e.get("upload") or {}).get("conversation_id"))


def load_manifest(root: Path | None = None) -> dict:
    """The shared corpus (manifest.json, tracked in git) together with the documents attached to single chats (manifest.uploads.json, never committed)."""
    root = root or corpus_dir()
    m = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    extra = root / UPLOADS
    if extra.exists():
        have = {e["file"] for e in m["files"]}
        m["files"] = m["files"] + [e for e in json.loads(extra.read_text(encoding="utf-8")).get("files", []) if e["file"] not in have]
    return m


def save_manifest(m: dict, root: Path | None = None) -> None:
    """Write the manifest back, keeping chat-attached documents out of the tracked file. Atomic: a crash never leaves a half-written file."""
    root = root or corpus_dir()
    shared = {**m, "files": [e for e in m["files"] if not _chat_entry(e)]}
    private = {"files": [e for e in m["files"] if _chat_entry(e)]}
    for name, body in (("manifest.json", shared), (UPLOADS, private)):
        path = root / name
        if name == UPLOADS and not private["files"] and not path.exists():
            continue
        tmp = root / (name + ".tmp")
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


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
