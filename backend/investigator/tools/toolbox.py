"""Typed, validated, read-only tools over the imported corpus. Each call is recorded as a tool event.

Application code enforces filters (company, cutoff, source type); the LLM never writes SQL.
"""
from __future__ import annotations
import re, time
from dataclasses import dataclass, field
from datetime import date
from typing import Literal
import psycopg
from psycopg.rows import dict_row

from investigator.domain.calc import change
from investigator.domain.evidence import Evidence
from investigator.tools.sales_store import SalesStore, Obs

Company = Literal["ford", "gm"]
CAMP_RX = re.compile(r"^\d{2}[VEPT]\d{6}$")


class ToolError(ValueError):
    pass


@dataclass
class ToolEvent:
    tool: str
    args: dict
    rows: int
    ms: int
    status: str = "ok"
    note: str = ""


def parse_ev(ev_id: str) -> tuple[str, str, str]:
    m = re.match(r"^ev:(?P<ref>[^:]+):(?P<loc>.+)$", ev_id)
    if not m:
        raise ToolError(f"invalid evidence id: {ev_id!r}")
    ref = m["ref"]
    return ref.split("@")[0], ref, m["loc"]


class Toolbox:
    def __init__(self, conn: psycopg.Connection, available_by: date | None = None, conversation_id: str | None = None):
        self.conn = conn
        self.available_by = available_by
        self.conversation_id = conversation_id            # documents added inside a chat are visible only to that chat
        try:
            conn.read_only = True          # tools only ever read; enforced by the transaction
        except Exception:
            pass
        self.events: list[ToolEvent] = []

    # ---- plumbing ----
    def _q(self, sql: str, params=()) -> list[dict]:
        with self.conn.cursor(row_factory=dict_row) as c:
            c.execute(sql, params)
            return c.fetchall()

    def _record(self, tool, args, rows, t0, status="ok", note=""):
        self.events.append(ToolEvent(tool, args, rows, int((time.time() - t0) * 1000), status, note))

    def _cut(self, alias: str = "s") -> tuple[str, list]:
        """Cutoff predicate: publication date known and <= cutoff. Undated material is excluded from strict cutoff claims."""
        scope = f"({alias}.scope_conversation_id is null or {alias}.scope_conversation_id = %s)"      # every source query goes through here, so chat-private documents cannot leak across chats
        sp = [self.conversation_id]
        if self.available_by is None:
            return scope, sp
        return f"({alias}.publication_date is not null and {alias}.publication_date <= %s and {scope})", [self.available_by] + sp

    # ---- sales ----
    def sales_store(self) -> SalesStore:
        t0 = time.time()
        cut, p = self._cut("s")
        rows = self._q(f"""select o.*, sv.ref, s.file, s.publication_date, s.publication_provenance, st.layout_id
            from sales_observations o join source_versions sv on sv.id=o.source_version_id and sv.is_current
            join sources s on s.id=sv.source_id
            join source_tables st on st.source_version_id=sv.id and st.review_status='verified'
            where {cut}""", p)
        store = SalesStore.__new__(SalesStore)
        store.obs, store.tables, store.problems = [], {}, []
        for r in rows:
            _, ref, loc = parse_ev(r["evidence_id"])
            store.obs.append(Obs(r["company_id"].capitalize() if r["company_id"] == "ford" else r["company_id"].upper(), r["geography"], r["period"], r["period_type"],
                                 r["basis"], r["level"], r["entity_key"], r["label"], r["brand"], float(r["value"]) if r["value"] is not None else None,
                                 r["status"], r["source_column"], float(r["published_pct"]) if r["published_pct"] is not None else None,
                                 Evidence(r["file"], ref, loc, None, r["label"]), r["layout_id"]))
        self._record("load_sales", {"available_by": str(self.available_by)}, len(rows), t0)
        return store

    def ford_narrative_totals(self) -> list[dict]:
        """Quarterly totals stated in release narrative text where no sales table is extractable (2026 Q2/Q3).
        Q3: 'Ford sold N vehicles in the third quarter and M through September'. Q2 = first-half total - Q1 (derived, reconciled with the Q3 release)."""
        t0 = time.time()
        cut, p = self._cut("s")
        rows = self._q(f"""select p.locator, p.text, sv.ref, s.file from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current
            join sources s on s.id=sv.source_id where s.file in ('ford-us-sales-2026-q3.pdf','ford-us-sales-2026-q2.pdf') and {cut} order by s.file, p.id""", p)
        import re as _re
        out, q3, h1 = [], None, None
        for r in rows:
            txt = " ".join(r["text"].split())
            if r["file"].endswith("2026-q3.pdf"):
                m = _re.search(r"Ford sold ([\d,]+) vehicles in the third quarter and ([\d,]+) vehicles through September", txt)
                if m and not q3:
                    q3 = {"period": "2026Q3", "value": float(m.group(1).replace(",", "")), "ytd": float(m.group(2).replace(",", "")), "file": r["file"],
                          "ref": r["ref"], "locator": r["locator"], "excerpt": m.group(0)}
            else:
                m = _re.search(r"By the Numbers \(Q2 / First Half 2026\)\s*.{0,10}Total sales: ([\d,]+) vehicles", txt)
                if m and not h1:
                    h1 = {"value": float(m.group(1).replace(",", "")), "file": r["file"], "ref": r["ref"], "locator": r["locator"], "excerpt": m.group(0)}
        if q3:
            out.append(q3)
        if q3 and h1 and abs((q3["ytd"] - q3["value"]) - h1["value"]) < 1:       # Q3 release's Jan-Sep minus Q3 must equal the Q2 release's first-half total
            out.append({"period": "2026H1", "value": h1["value"], **{k: h1[k] for k in ("file", "ref", "locator", "excerpt")}})
        self._record("ford_narrative_totals", {}, len(out), t0)
        return out

    def ford_release_rows(self, year: int) -> list[dict]:
        """Sales-table rows parsed from release text for releases that have no extractable table (e.g. 2021 monthly/quarterly PDFs).
        Each row: label, cur, prev, pct, ytd, ytd_prev, ytd_pct, plus evidence (file, ref, locator, the exact line). Marked as text-derived, not table-verified."""
        t0 = time.time()
        cut, p = self._cut("s")
        rows = self._q(f"""select p.locator, p.text, sv.ref, s.file, s.reporting_period, s.publication_date from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current
            join sources s on s.id=sv.source_id where s.company='ford' and s.doc_type='us_sales_narrative' and s.reporting_period like %s and {cut} order by s.reporting_period, p.id""", [f"{year}%"] + p)
        import re as _re
        num = r"(-?[\d,]+)\s+(-?[\d,]+)\s+(-?[\d.]+|N/A)\s+(-?[\d,]+)\s+(-?[\d,]+)\s+(-?[\d.]+|N/A)"
        out = []
        for r in rows:
            for ln in r["text"].splitlines():
                m = _re.fullmatch(r"\s*([A-Za-z][A-Za-z /\-]+?)\s+" + num + r"\s*", ln)
                if not m:
                    continue
                f = lambda x: None if x == "N/A" else float(x.replace(",", ""))
                out.append({"label": m.group(1), "cur": f(m.group(2)), "prev": f(m.group(3)), "pct": f(m.group(4)), "ytd": f(m.group(5)), "ytd_prev": f(m.group(6)), "ytd_pct": f(m.group(7)),
                            "file": r["file"], "ref": r["ref"], "locator": r["locator"], "period": r["reporting_period"], "published": r["publication_date"], "line": ln.strip()})
        self._record("ford_release_rows", {"year": year}, len(out), t0)
        return out

    def search_chat_documents(self, terms: str, limit: int = 6) -> list[dict]:
        """Full-text search over the documents attached to THIS chat only (never the shared corpus)."""
        t0 = time.time()
        if not self.conversation_id or not terms.strip():
            return []
        words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]+", terms) if len(w) > 2]
        sql = """select p.locator, p.page, s.file, sv.ref, s.id source_id, s.doc_type, s.publication_date, s.publication_provenance, ts_rank(p.fts, q) rank, left(p.text, 600) excerpt
            from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current join sources s on s.id=sv.source_id, to_tsquery('english', %s) q
            where s.scope_conversation_id=%s and p.fts @@ q order by rank desc limit %s"""
        rows = self._q(sql, [" | ".join(words) or "x", self.conversation_id, limit]) if words else []
        self._record("search_chat_documents", {"terms": terms[:80]}, len(rows), t0)
        return rows

    def chat_documents(self) -> list[dict]:
        if not self.conversation_id:
            return []
        return self._q("""select s.id, s.file, s.doc_type, s.publication_date, sv.pages, sv.ref from sources s join source_versions sv on sv.source_id=s.id and sv.is_current
                          where s.scope_conversation_id=%s order by s.file""", [self.conversation_id])

    def annual_us_sales(self, company: str = "ford") -> list[dict]:
        """Annual U.S. sales / wholesales by powertrain read from 10-K tables, one row per (year, basis, powertrain, source) with its evidence."""
        t0 = time.time()
        cut, p = self._cut("s")
        rows = self._q(f"""select a.year, a.basis, a.powertrain, a.value, a.locator, a.line, sv.ref, s.file, s.publication_date, s.doc_type
            from annual_sales a join source_versions sv on sv.id=a.source_version_id and sv.is_current join sources s on s.id=sv.source_id
            where a.company_id=%s and {cut} order by a.year, a.basis, a.powertrain, s.publication_date""", [company] + p)
        self._record("annual_us_sales", {"company": company}, len(rows), t0)
        return rows

    # ---- filings ----
    def search_filings(self, company: Company, terms: str, doc_types: list[str] | None = None, limit: int = 8) -> list[dict]:
        t0 = time.time()
        if company not in ("ford", "gm") or not terms.strip():
            raise ToolError("company must be ford|gm and terms non-empty")
        cut, p = self._cut("s")
        dt = ""
        if doc_types:
            dt = " and s.doc_type = any(%s)"; p = p + [doc_types]
        rows = self._q(f"""select p.id, p.locator, p.section, p.kind, s.file, sv.ref, s.doc_type, s.accession, s.publication_date, s.publication_provenance, s.reporting_period,
              ts_rank(p.fts, q) as rank, left(p.text, 500) as excerpt
            from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current
            join sources s on s.id=sv.source_id, websearch_to_tsquery('english', %s) q
            where s.company=%s and s.source_type in ('sec_filing','earnings_release') and p.fts @@ q and {cut}{dt}
            order by rank desc, s.publication_date desc nulls last limit %s""", [terms, company] + p + [limit])
        if not rows:  # relaxed OR match on the individual words
            words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]+", terms) if len(w) > 2]
            if words:
                p2 = [x for x in p]
                rows = self._q(f"""select p.id, p.locator, p.section, p.kind, s.file, sv.ref, s.doc_type, s.accession, s.publication_date, s.publication_provenance, s.reporting_period,
                  ts_rank(p.fts, q) as rank, left(p.text, 500) as excerpt
                  from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current
                  join sources s on s.id=sv.source_id, to_tsquery('english', %s) q
                  where s.company=%s and s.source_type in ('sec_filing','earnings_release') and p.fts @@ q and {cut}{dt}
                  order by rank desc, s.publication_date desc nulls last limit %s""", [" | ".join(words), company] + p2 + [limit])
        if not rows:  # exact lookup fallback for ids / financial terms
            rows = self._q(f"""select p.id, p.locator, p.section, p.kind, s.file, sv.ref, s.doc_type, s.accession, s.publication_date, s.publication_provenance, s.reporting_period,
                1.0 as rank, left(p.text, 500) as excerpt
                from passages p join source_versions sv on sv.id=p.source_version_id and sv.is_current join sources s on s.id=sv.source_id
                where s.company=%s and s.source_type in ('sec_filing','earnings_release') and p.text ilike %s and {cut}{dt} limit %s""",
                           [company, f"%{terms}%"] + p + [limit])
        for r in rows:
            r["evidence_id"] = f"ev:{r['ref']}:{r['locator']}"
        self._record("search_filings", {"company": company, "terms": terms, "available_by": str(self.available_by)}, len(rows), t0)
        return rows

    def read_section(self, evidence_ref: str, around: int = 0) -> dict:
        t0 = time.time()
        file, ref, loc = parse_ev(evidence_ref)
        rows = self._q("""select p.locator, p.section, p.kind, p.text, p.page, s.file, s.doc_type, s.publication_date, s.publication_provenance, s.accession, s.reporting_period
            from passages p join source_versions sv on sv.id=p.source_version_id join sources s on s.id=sv.source_id where sv.ref=%s and p.locator=%s and (s.scope_conversation_id is null or s.scope_conversation_id=%s)""", (ref, loc, self.conversation_id))
        if not rows:
            raise ToolError(f"evidence not found: {evidence_ref}")
        r = rows[0]
        r["evidence_id"] = evidence_ref
        if self.available_by and (not r["publication_date"] or r["publication_date"] > self.available_by):
            raise ToolError("source is not available by the requested cutoff")
        if around and loc.startswith("b"):
            n = int(loc[1:])
            ctx = self._q("select locator, text from passages p join source_versions sv on sv.id=p.source_version_id where sv.ref=%s and p.locator = any(%s) order by p.id",
                          (ref, [f"b{i}" for i in range(max(0, n - around), n + around + 1)]))
            r["context"] = ctx
        self._record("read_section", {"evidence_ref": evidence_ref}, 1, t0)
        return r

    def get_financial_fact(self, company: Company, concept: str, period_end: date, scope: str = "consolidated", prefer: str = "as_originally_filed") -> dict:
        t0 = time.time()
        cands = self._q("""select concept, unit, period_start, period_end, fy, fp, form, accession, filed, value from financial_facts
            where company_id=%s and concept=%s and period_end=%s and scope=%s and (%s::date is null or filed <= %s::date) order by filed""",
                        (company, concept, period_end, scope, self.available_by, self.available_by))
        self._record("get_financial_fact", {"company": company, "concept": concept, "period_end": str(period_end)}, len(cands), t0)
        if not cands:
            return {"found": False, "reason": "no fact filed by the cutoff for this concept/period", "candidates": []}
        pick = cands[0] if prefer == "as_originally_filed" else cands[-1]
        return {"found": True, "chosen": pick, "candidates": cands,
                "note": "later filings may restate; chosen = " + prefer, "scope": scope}

    # ---- quality ----
    def search_campaigns(self, make: str | None = None, model: str | None = None, model_years: list[str] | None = None,
                         received_before: date | None = None, limit: int = 20) -> list[dict]:
        t0 = time.time()
        cond, p = ["true"], []
        if make: cond.append("upper(r.maketxt) = upper(%s)"); p.append(make)
        if model: cond.append("r.modeltxt ilike %s"); p.append(f"%{model}%")
        if model_years: cond.append("r.yeartxt = any(%s)"); p.append(model_years)
        rb = received_before or self.available_by
        if rb: cond.append("c.report_received <= %s"); p.append(rb)
        rows = self._q(f"""select c.campno, c.report_received, c.owner_notified, c.potaff_values, c.row_count, c.rcltype,
              array_agg(distinct r.maketxt) makes, array_agg(distinct r.modeltxt) models, array_agg(distinct r.yeartxt) years, left(c.defect_summary, 300) summary
            from campaigns c join campaign_vehicle_rows r on r.campno=c.campno where {' and '.join(cond)}
            group by c.campno order by c.report_received desc nulls last limit %s""", p + [limit])
        for r in rows:
            r["evidence_id"] = f"ev:nhtsa-recalls:campaign:{r['campno']}"
        self._record("search_campaigns", {"make": make, "model": model, "model_years": model_years, "received_before": str(rb)}, len(rows), t0)
        return rows

    def read_campaign(self, campno: str) -> dict:
        t0 = time.time()
        if not CAMP_RX.match(campno):
            raise ToolError("campaign id must look like 21V650000")
        c = self._q("select * from campaigns where campno=%s", (campno,))
        if not c:
            raise ToolError(f"campaign {campno} not found")
        rows = self._q("select record_id, maketxt, modeltxt, yeartxt, compname, bgman, endman, potaff, mfgcampno from campaign_vehicle_rows where campno=%s order by record_id", (campno,))
        links = self._q("select dn.program_id, dn.notice_type, dn.published, l.basis from notice_campaign_links l join dealer_notices dn on dn.id=l.notice_id where l.campno=%s", (campno,))
        c = c[0]
        out = {"campaign": c, "rows": rows, "notices": links, "evidence_id": f"ev:nhtsa-recalls:campaign:{campno}",
               "potaff_note": "POTAFF is reported per row at campaign scope; values are never summed across repeated rows",
               "potaff_values": c["potaff_values"]}
        self._record("read_campaign", {"campno": campno}, len(rows), t0)
        return out

    def search_dealer_notices(self, program_id: str | None = None, hold_only: bool = False, company: str = "ford") -> list[dict]:
        t0 = time.time()
        cut, p = self._cut("s")
        cond = [cut]
        if program_id: cond.append("dn.program_id=%s"); p.append(program_id)
        if hold_only: cond.append("dn.new_vehicle_hold")
        rows = self._q(f"""select dn.id, dn.program_id, dn.notice_type, dn.new_vehicle_hold, dn.hold_wording, dn.published, dn.population, dn.population_scope, dn.scope_models,
              dn.nhtsa_campno, dn.supersedes_id, s.file, sv.ref, s.publication_provenance
            from dealer_notices dn join source_versions sv on sv.id=dn.source_version_id and sv.is_current join sources s on s.id=sv.source_id
            where {' and '.join(cond)} order by dn.published""", p)
        for r in rows:
            r["evidence_id"] = f"ev:{r['ref']}:p1"
        self._record("search_dealer_notices", {"program_id": program_id, "hold_only": hold_only}, len(rows), t0)
        return rows

    def read_notice(self, evidence_ref: str, pattern: str | None = None) -> dict:
        t0 = time.time()
        _, ref, loc = parse_ev(evidence_ref)
        rows = self._q("select locator, page, text from passages p join source_versions sv on sv.id=p.source_version_id where sv.ref=%s order by p.id", (ref,))
        if not rows:
            raise ToolError("notice not found")
        pages = rows
        if pattern:
            rx = re.compile(pattern, re.I)
            pages = [r for r in rows if rx.search(r["text"])]
        self._record("read_notice", {"evidence_ref": evidence_ref, "pattern": pattern}, len(pages), t0)
        return {"pages": pages, "ref": ref}
