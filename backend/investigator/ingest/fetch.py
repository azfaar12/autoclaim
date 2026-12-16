"""Manifest-driven downloader for additional public source files (hash-verified, never executed).

Adds entries to corpus manifest.json; files that cannot be retrieved are recorded under `unretrieved` (and become coverage gaps on import).
"""
from __future__ import annotations
import json, time
from pathlib import Path
import httpx

from investigator.core.config import corpus_dir
from investigator.ingest.manifest import sha256_file, pdf_page_count

UA = {"User-Agent": "Mozilla/5.0 (compatible; investigator-fetch/1.0)"}
Q4 = "https://s205.q4cdn.com/882619693/files/doc_news"
# Ford U.S. quarterly sales releases found by URL probing (public investor-relations hosting).
FORD_RELEASES = {
    "ford-us-sales-2023-q3.pdf": f"{Q4}/2023/Oct/04/q3-2023-sales-final.pdf",
    "ford-us-sales-2023-q4.pdf": f"{Q4}/2024/Jan/04/q4-2023-sales-final.pdf",
    "ford-us-sales-2024-q1.pdf": f"{Q4}/2024/Apr/03/q1-2024-sales-final.pdf",
    "ford-us-sales-2024-q2.pdf": f"{Q4}/2024/Jul/03/q2-2024-sales-final.pdf",
    "ford-us-sales-2024-q4.pdf": f"{Q4}/2025/Jan/03/Ford-U-S-Q4-2024-Sales-Release.pdf",
    "ford-us-sales-2025-q1.pdf": f"{Q4}/2025/Apr/01/Ford-U-S-Q1-2025-Sales-Release.pdf",
    "ford-us-sales-2025-q4.pdf": f"{Q4}/2026/Jan/06/Ford-U-S-Q4-2025-Sales-Release.pdf",
    "ford-us-sales-2026-q1.pdf": f"{Q4}/2026/Apr/02/Ford-U-S-Q1-2026-Sales-Release.pdf",
    "ford-us-sales-2026-q2.pdf": f"{Q4}/2026/Jul/02/Ford-U-S-Q2-2026-Sales-Release.pdf",
    "ford-us-sales-2026-q3.pdf": f"{Q4}/2026/Oct/02/Ford-U-S-Q3-2026-Sales-Release.pdf",
}


def _save_manifest(root: Path, m: dict) -> None:
    tmp = root / "manifest.json.tmp"
    tmp.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(root / "manifest.json")


def fetch_all(items: dict[str, str] | None = None, root: Path | None = None) -> dict:
    root = root or corpus_dir()
    items = items or FORD_RELEASES
    m = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    have = {e["file"]: e for e in m["files"]}
    report = {"added": [], "existing": [], "failed": []}
    for name, url in items.items():
        path = root / name
        if name in have and path.exists():
            report["existing"].append(name); continue
        try:
            r = httpx.get(url, headers=UA, timeout=60, follow_redirects=True)
            r.raise_for_status()
            if not r.content.startswith(b"%PDF"):
                raise ValueError("response is not a PDF")
            path.write_bytes(r.content)
            entry = {"file": name, "url": url, "bytes": path.stat().st_size, "sha256": sha256_file(path), "pages": pdf_page_count(path)}
            m["files"] = [e for e in m["files"] if e["file"] != name] + [entry]
            m["unretrieved"] = [u for u in m.get("unretrieved", []) if u.get("file") != name]
            report["added"].append(name)
        except Exception as e:
            report["failed"].append({"file": name, "error": str(e)[:150]})
            if not any(u.get("file") == name for u in m.get("unretrieved", [])):
                m.setdefault("unretrieved", []).append({"file": name, "url": url, "error": str(e)[:150]})
        time.sleep(0.5)
    _save_manifest(root, m)
    return report
