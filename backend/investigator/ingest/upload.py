"""Add one user-chosen document to the corpus: validate, store under a safe name, register in the manifest, import it.

The corpus is shared evidence, so every step is conservative: allow-listed types, size cap, content sniffing, safe file name,
the original bytes are hash-pinned in the manifest, and the user's date/company choices are recorded as user-supplied (never as document facts).
"""
from __future__ import annotations
import hashlib
import re
import threading
from datetime import date
from pathlib import Path

from investigator.core.config import corpus_dir
from investigator.ingest import ingest as ing
from investigator.ingest.manifest import load_manifest, save_manifest

MAX_BYTES = 25 * 1024 * 1024
COMPANIES = ("ford", "gm", "other")
DOC_KINDS = {"sales_release": "Sales / deliveries release", "filing": "Filing or earnings release", "recall_notice": "Recall or dealer notice", "other": "Other document"}
_lock = threading.Lock()
_import_lock = threading.Lock()
OWNERS: dict[str, str] = {}                  # file -> id of the user who uploaded it: only that user can read its import status
JOBS: dict[str, dict] = {}                   # file -> {"status": processing|imported|failed, ...}; in-memory is enough: the answer to "did it work" is also visible on the Corpus page


class UploadError(ValueError):
    pass


def _safe_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).name).strip(".-_") or "document"
    stem, dot, ext = base.rpartition(".")
    return ((stem[:80].strip("-_.")) or "document") + "." + ext.lower() if dot else base[:80]


def sniff(data: bytes, name: str) -> str:
    low = name.lower()
    if low.endswith(".pdf"):
        if not data.startswith(b"%PDF"):
            raise UploadError("The file is named .pdf but is not a PDF.")
        return "pdf"
    if low.endswith((".html", ".htm")):
        if b"<" not in data[:4096]:
            raise UploadError("The file does not look like HTML.")
        return "html"
    raise UploadError("Only PDF and HTML documents can be added.")


def add_document(data: bytes, filename: str, company: str, doc_kind: str, reporting_period: str | None = None,
                 publication_date: str | None = None, run_import: bool = True, conversation_id: str | None = None, uploader: str | None = None) -> dict:
    if len(data) > MAX_BYTES:
        raise UploadError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if not data:
        raise UploadError("The file is empty.")
    if company not in COMPANIES:
        raise UploadError("Choose Ford, GM or Other.")
    if doc_kind not in DOC_KINDS:
        raise UploadError("Choose a document type.")
    fmt = sniff(data, filename)
    if reporting_period and not re.fullmatch(r"20\d\d(Q[1-4]|-\d\d)?", reporting_period):
        raise UploadError("Period must look like 2024Q3, 2024-05 or 2024.")
    pub = None
    if publication_date:
        try:
            pub = date.fromisoformat(publication_date)
        except ValueError:
            raise UploadError("Publication date must be YYYY-MM-DD.") from None
        if pub > date.today():
            raise UploadError("Publication date is in the future.")
    sha = hashlib.sha256(data).hexdigest()
    root = corpus_dir()
    with _lock:                                                    # one manifest writer at a time
        m = load_manifest(root)
        # a chat-private document never reveals other chats' files: only corpus-wide documents and this chat's own count as duplicates
        dup = next((e for e in m["files"] if e["sha256"] == sha and (not (e.get("upload") or {}).get("conversation_id") or (e.get("upload") or {}).get("conversation_id") == conversation_id)), None)
        if dup and conversation_id and not (dup.get("upload") or {}).get("conversation_id"):
            return {"status": "duplicate", "file": dup["file"], "message": "This document is already in the shared corpus, so it is available in every chat."}
        if dup:
            return {"status": "duplicate", "file": dup["file"], "message": f"This exact file is already in the corpus as {dup['file']}."}
        name = _safe_name(filename)
        if conversation_id:
            name = f"chat-{conversation_id[:8]}-{name}"          # distinct name per chat: same file in two chats stays two private sources
        existing = root / name
        adopted = existing.exists() and hashlib.sha256(existing.read_bytes()).hexdigest() == sha and not any(e["file"].lower() == name.lower() for e in m["files"])
        if not adopted and (any(e["file"].lower() == name.lower() for e in m["files"]) or existing.exists()):
            stem, _, ext = name.rpartition(".")
            name = f"{stem}-{sha[:8]}.{ext}"
        pages = None
        path = root / name
        if not adopted:                                   # same bytes already sitting unregistered in the folder: register them in place
            path.write_bytes(data)
        try:
            if fmt == "pdf":
                import pdfplumber
                try:
                    with pdfplumber.open(path) as p:
                        pages = len(p.pages)
                except Exception:
                    raise UploadError("The PDF could not be opened (damaged or password protected).") from None
                if pages > 400:
                    raise UploadError("The PDF has more than 400 pages.")
            entry = {"file": name, "url": None, "bytes": len(data), "sha256": sha, "pages": pages,
                     "upload": {"company": company, "doc_kind": doc_kind, "reporting_period": reporting_period,
                                "publication_date": pub.isoformat() if pub else None, "original_name": Path(filename).name[:200],
                                "conversation_id": conversation_id}}
            m["files"].append(entry)
            save_manifest(m, root)
        except Exception:
            if not adopted:
                path.unlink(missing_ok=True)
            raise
    if not run_import:
        return {"status": "registered", "file": name}
    if uploader:
        OWNERS[name] = uploader
    JOBS[name] = {"status": "processing", "file": name, "message": "Importing: reading pages and building the search index…"}
    threading.Thread(target=_import_job, args=(name,), daemon=True).start()
    return dict(JOBS[name])


def _import_job(name: str) -> None:
    try:
        with _import_lock:
            report = ing.run_import(only=[name])
        fail = [f for f in report["failures"] if f["file"] == name]
        info = report["files"].get(name)
        if fail:
            JOBS[name] = {"status": "failed", "file": name, "message": "The document was stored but could not be imported: " + fail[0]["error"]}
        else:
            JOBS[name] = {"status": "imported", "file": name, "counts": info if isinstance(info, dict) else {}, "message": "Added. It can now be cited in answers."}
    except Exception as e:  # never leave the UI polling forever
        JOBS[name] = {"status": "failed", "file": name, "message": f"Import failed: {type(e).__name__}"}


def job_status(name: str, user_id: str | None = None) -> dict:
    owner = OWNERS.get(name)
    if owner and owner != user_id:                                   # someone else's upload looks exactly like a file that is not being imported
        return {"status": "unknown", "file": name, "message": "No import is running for this file (the server may have restarted). Check the Corpus page."}
    return JOBS.get(name) or {"status": "unknown", "file": name, "message": "No import is running for this file (the server may have restarted). Check the Corpus page."}
