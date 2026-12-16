"""Per-file metadata: type, company, accession, reporting period, publication date with provenance."""
from __future__ import annotations
import json, re
from datetime import date, datetime
from pathlib import Path
import pdfplumber
from lxml import html as lh
from investigator.core.config import corpus_dir
from investigator.ingest.manifest import load_manifest

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DATE_RX = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),\s+(20\d\d)\b")


NARRATIVE_ONLY_RELEASES = {"ford-us-sales-2023-q3.pdf", "ford-us-sales-2023-q4.pdf", "ford-us-sales-2024-q1.pdf", "ford-us-sales-2024-q2.pdf",
                           "ford-us-sales-2026-q2.pdf", "ford-us-sales-2026-q3.pdf"}


def first_date(text: str) -> date | None:
    m = DATE_RX.search(text)
    return date(int(m.group(3)), MONTHS[m.group(1).lower()[:3]], int(m.group(2))) if m else None


def _pdf_text(path: Path, pages: int = 1) -> tuple[str, dict]:
    with pdfplumber.open(path) as p:
        return "\n".join((pg.extract_text() or "") for pg in p.pages[:pages]), dict(p.metadata)


def _pdf_meta_date(meta: dict) -> date | None:
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", meta.get("CreationDate", "") or "")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _submissions(root: Path) -> dict[str, list[dict]]:
    out = {}
    for co in ("ford", "gm"):
        d = json.loads((root / f"{co}-submissions.json").read_text(encoding="utf-8"))["filings"]["recent"]
        out[co] = [{k: d[k][i] for k in d} for i in range(len(d["form"]))]
    return out


def _sec_match(subs, co, form, report_date):
    for r in subs[co]:
        if r["form"] == form and r["reportDate"] == report_date:
            return r
    return None


def release_period(text: str) -> str | None:
    """Period a Ford/GM sales release covers, from its own title: 'AUGUST 2022 SALES' -> 2022-08, 'FIRST QUARTER 2021 SALES' -> 2021Q1, 'Q3 2025' -> 2025Q3."""
    t = text.upper()
    m = re.search(r"\b(JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER)\s+(20\d\d)\s+(?:U\.S\.\s+)?SALES", t)
    if m:
        return f"{m.group(2)}-{MONTHS[m.group(1).lower()[:3]]:02d}"
    m = re.search(r"\b(FIRST|SECOND|THIRD|FOURTH)\s+QUARTER\s+(20\d\d)", t)
    if m:
        return f"{m.group(2)}Q{ {'FIRST': 1, 'SECOND': 2, 'THIRD': 3, 'FOURTH': 4}[m.group(1)] }"
    m = re.search(r"\bQ([1-4])\s+(20\d\d)\b", t)
    return f"{m.group(2)}Q{m.group(1)}" if m else None


def _detect_10k_year(path: Path) -> int | None:
    """FY of a Form 10-K / annual report PDF, from its own text ('FORM 10-K' + 'fiscal year ended December 31, YYYY')."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(path))
        try:
            for i in range(len(pdf)):
                t = pdf[i].get_textpage().get_text_range()
                if re.search(r"FORM\s+10-K", t) and (m := re.search(r"fiscal year ended\s+December\s+31,\s+(20\d\d)", t, re.I)):
                    return int(m.group(1))
        finally:
            pdf.close()
    except Exception:
        return None
    return None


def build(root: Path | None = None, only: list[str] | None = None) -> dict[str, dict]:
    root = root or corpus_dir()
    subs = _submissions(root)
    out: dict[str, dict] = {}
    urls = {e["file"]: e.get("url") for e in load_manifest(root)["files"]}
    for e in load_manifest(root)["files"]:
        f = e["file"]; path = root / f
        if only and f not in only:
            continue                                  # classify just what is being imported (parsing every PDF made single-file imports slow)
        m = dict(file=f, url=urls[f], company=None, source_type=None, doc_type=None, accession=None, reporting_period=None,
                 publication_date=None, publication_provenance="unknown", kind=None, scope_conversation_id=None)
        co = "ford" if f.lower().startswith("ford") else "gm" if f.lower().startswith("gm") else None
        m["company"] = co
        up = next((e.get("upload") for e in load_manifest(root)["files"] if e["file"] == f), None)
        if up:                                      # added from the UI: classification comes from the user's choices, dates from the document where it has one
            co = up["company"] if up["company"] in ("ford", "gm") else None
            m["scope_conversation_id"] = up.get("conversation_id")
            kind_map = {"sales_release": ("sales_release", "us_sales_narrative"), "filing": ("uploaded_filing", "uploaded_filing"),
                        "recall_notice": ("uploaded_notice", "uploaded_notice"), "other": ("uploaded_document", "uploaded_document")}
            st, dt = kind_map[up["doc_kind"]]
            m.update(company=co, source_type=st, doc_type=dt, reporting_period=up.get("reporting_period"))
            if f.lower().endswith(".pdf"):
                txt, meta = _pdf_text(path)
                m["kind"] = "pdf_text"
            else:
                txt, meta = lh.fromstring(path.read_bytes()).text_content(), {}
                m["kind"] = "html"
            d = first_date(txt)
            if f.lower().endswith(".pdf") and up["doc_kind"] == "sales_release":
                det = release_period(_pdf_text(path, 3)[0])
                if det and (not m.get("reporting_period") or len(m["reporting_period"]) == 4):       # the user gave only a year (or nothing): the release's own title is more precise
                    m["reporting_period"] = det
            fy = _detect_10k_year(path) if (co and f.lower().endswith(".pdf") and up["doc_kind"] in ("filing", "other")) else None
            sec = _sec_match(subs, co, "10-K", f"{fy}-12-31") if fy else None
            if fy:                                  # a Form 10-K / annual report: identify it from the SEC submissions index instead of guessing a date
                m.update(source_type="sec_filing", doc_type="10-K", reporting_period=f"{fy}-12-31")
            if up.get("publication_date"):
                m.update(publication_date=date.fromisoformat(up["publication_date"]), publication_provenance="user_supplied")
                if sec: m.update(accession=sec["accessionNumber"])
            elif sec:
                m.update(accession=sec["accessionNumber"], publication_date=date.fromisoformat(sec["filingDate"]), publication_provenance="sec_submissions")
            elif d:
                m.update(publication_date=d, publication_provenance="document_text")
            elif _pdf_meta_date(meta):
                m.update(publication_date=_pdf_meta_date(meta), publication_provenance="pdf_metadata")
            out[f] = m
            continue
        if f.endswith("companyfacts.json") or f.endswith("submissions.json"):
            m.update(source_type="sec_json", kind="sec_json", company=co, doc_type=f.split("-")[1].split(".")[0])
        elif f == "recalls-post-2010.zip":
            m.update(source_type="recall_archive", kind="recalls", company="nhtsa", doc_type="nhtsa_flat_file")
        elif f == "recall-fields.txt":
            m.update(source_type="recall_spec", kind="text", company="nhtsa", doc_type="field_spec")
        elif re.fullmatch(r"Ford-(Q[1-4]|[A-Z][a-z]+)-(20\d\d)-Sales-Release-Final\.pdf", f):
            mm = re.fullmatch(r"Ford-(Q[1-4]|[A-Z][a-z]+)-(20\d\d)-Sales-Release-Final\.pdf", f)
            per = f"{mm.group(2)}{mm.group(1)}" if mm.group(1).startswith("Q") else f"{mm.group(2)}-{MONTHS[mm.group(1).lower()[:3]]:02d}"
            txt, meta = _pdf_text(path)
            m.update(source_type="sales_release", kind="pdf_text", doc_type="us_sales_narrative", reporting_period=per)
            d = first_date(txt)
            if d: m.update(publication_date=d, publication_provenance="document_text")
            elif _pdf_meta_date(meta): m.update(publication_date=_pdf_meta_date(meta), publication_provenance="pdf_metadata")
        elif re.search(r"-(us-sales|us-deliveries)-20\d\d-q\d\.pdf$", f):
            q = re.search(r"(20\d\d)-q(\d)", f)
            txt, meta = _pdf_text(path)
            d = first_date(txt)
            m.update(source_type="sales_release", kind="sales_pdf", doc_type="us_sales" if co == "ford" else "us_deliveries",
                     reporting_period=f"{q.group(1)}Q{q.group(2)}")
            if f in NARRATIVE_ONLY_RELEASES:       # no extractable sales table (image slides or table dropped): narrative text only
                m.update(kind="pdf_text", doc_type="us_sales_narrative")
            if d: m.update(publication_date=d, publication_provenance="document_text")
            elif _pdf_meta_date(meta): m.update(publication_date=_pdf_meta_date(meta), publication_provenance="pdf_metadata")
        elif re.search(r"us-sales-20\d\d-q\d\.html$", f):
            q = re.search(r"(20\d\d)-q(\d)", f)
            txt = lh.fromstring(path.read_bytes()).text_content()
            m.update(source_type="sales_exhibit", kind="html", doc_type="us_sales_exhibit", reporting_period=f"{q.group(1)}Q{q.group(2)}",
                     publication_date=first_date(txt), publication_provenance="document_text" if first_date(txt) else "unknown")
        elif "25B45" in f or "25V163" in f:
            txt, meta = _pdf_text(path, 8)
            m.update(source_type="dealer_notice", kind="notice", company="ford")
            d = first_date(re.sub(r"^.*?(TO: All U\.S\.)", r"\1", txt, flags=re.S)) if "TO: All U.S." in txt else first_date(txt)
            if "TO: All" in txt:
                mm = re.search(r"TO: All U\.S\. Ford and Lincoln Dealers\s+(\w+ \d{1,2}, 20\d\d)", txt)
                d = first_date(mm.group(1)) if mm else first_date(txt.split("TO: All")[0] + txt.split("TO: All")[1][:200])
            if d: m.update(publication_date=d, publication_provenance="document_text")
            else: m.update(publication_date=_pdf_meta_date(meta), publication_provenance="pdf_metadata")
        elif "earnings" in f:
            txt = lh.fromstring(path.read_bytes()).text_content()
            m.update(source_type="earnings_release", kind="html", doc_type="8-K EX-99", reporting_period="2025Q3")
            nm = re.search(r"exhibit99to(\w+?)(\d{1,2})(20\d\d)\.htm", path.read_text(encoding="utf-8", errors="ignore"))
            if nm:
                mon = next((v for k, v in MONTHS.items() if nm.group(1).lower().startswith(k)), None)
                if mon: m.update(publication_date=date(int(nm.group(3)), mon, int(nm.group(2))), publication_provenance="document_text")
        else:
            # SEC periodic filings
            mm = re.search(r"(20\d\d-\d\d-\d\d)-10-([kq])", f)
            if mm: rd, form = mm.group(1), "10-" + mm.group(2).upper()
            elif f == "gm-2022-10k-bolt.html": rd, form = "2022-12-31", "10-K"
            elif f == "ford-2025-q2-10q.pdf": rd, form = "2025-06-30", "10-Q"
            elif f == "ford-2025-q3-10q.html": rd, form = "2025-09-30", "10-Q"
            elif f == "ford-2024-annual.pdf": rd, form = "2024-12-31", "10-K"
            else: rd = form = None
            if rd:
                r = _sec_match(subs, co, form, rd)
                m.update(source_type="sec_filing", kind="pdf_text" if f.endswith(".pdf") else "html", doc_type=form, reporting_period=rd)
                if r:
                    m.update(accession=r["accessionNumber"], publication_date=date.fromisoformat(r["filingDate"]),
                             publication_provenance="sec_submissions")
            else:
                m.update(source_type="unknown", kind="skip")
        out[f] = m
    return out
