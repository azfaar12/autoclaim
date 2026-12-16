"use client";
import { ChevronDown, FileText, FileUp, ListChecks, Search, ShieldAlert, TableProperties } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

interface Src { id: string; file: string; company: string | null; doc_type: string | null; source_type: string; reporting_period: string | null; publication_date: string | null; publication_provenance: string; pages: number | null; review_flags: unknown[] }
interface Summary {
  files: number; pdf_pages: number; passages: number; tables: number; tables_verified: number; sales_observations: number; campaigns: number; campaign_rows: number; dealer_notices: number;
  sales_periods: Record<string, string[]>; release_periods: Record<string, Record<string, "quarter" | "month">>; sources: Src[]; gaps: { company: string | null; period: string | null; metric: string | null; origin: string; reason: string }[];
  by_type: { t: string; n: number }[]; recall_range: { a: string | null; b: string | null }; annual_years: Record<string, number[]>;
  last_successful_import: { finished_at: string } | null; extraction_flags: number;
}

const TYPE_LABEL: Record<string, string> = { sales_release: "Sales releases", sec_filing: "SEC filings", earnings_release: "Earnings releases", sec_json: "SEC data", recall_archive: "Recall data", recall_spec: "Recall spec",
  dealer_notice: "Dealer notices", sales_exhibit: "Sales exhibits", uploaded_filing: "Added filings", uploaded_document: "Added documents", uploaded_notice: "Added notices", unknown: "Other" };
const TYPE_COLOR = ["bg-accent", "bg-accent-2", "bg-[#5ad1ff]", "bg-[#ffb3d9]", "bg-verified-bd", "bg-muted", "bg-border"];
const quarterRange = (periods: string[]) => {
  const all = periods.filter((p) => /^\d{4}Q[1-4]$/.test(p)).sort();
  const start = Math.min(2021, +(all[0]?.slice(0, 4) ?? 2021)), end = +(all.at(-1)?.slice(0, 4) ?? new Date().getFullYear());
  const out: string[] = []; for (let y = start; y <= end; y++) for (let q = 1; q <= 4; q++) out.push(`${y}Q${q}`);
  const last = all.at(-1) ?? ""; return out.filter((p) => p <= last);
};

function Stat({ icon: Icon, value, label, hint }: { icon: typeof FileText; value: string; label: string; hint?: string }) {
  return (
    <div className="surface rounded-2xl p-4">
      <div className="flex items-center gap-2 text-muted"><Icon className="size-4 text-accent" aria-hidden /><dt className="text-xs">{label}</dt></div>
      <dd className="display mt-2 text-3xl font-semibold tabular-nums">{value}</dd>
      {hint && <p className="mt-0.5 text-xs text-muted">{hint}</p>}
    </div>
  );
}

function Card({ title, sub, children }: { title: string; sub?: string; children: React.ReactNode }) {
  return (<section className="surface rounded-2xl p-4 sm:p-5"><div className="mb-3"><h2 className="headline text-base font-semibold">{title}</h2>{sub && <p className="mt-0.5 text-xs text-muted">{sub}</p>}</div>{children}</section>);
}

export function CorpusView() {
  const [s, setS] = useState<Summary | null>(null);
  const [err, setErr] = useState(false);
  const [q, setQ] = useState("");
  const [type, setType] = useState("all");
  const [allDocs, setAllDocs] = useState(false);
  const [allGaps, setAllGaps] = useState(false);
  const load = () => fetch("/api/inv/corpus/summary").then((r) => (r.ok ? r.json() : Promise.reject())).then(setS).catch(() => setErr(true));
  useEffect(() => { load(); window.addEventListener("corpus:changed", load); return () => window.removeEventListener("corpus:changed", load); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const docs = useMemo(() => (s?.sources ?? []).filter((x) => (type === "all" || x.source_type === type) && (!q.trim() || `${x.file} ${x.doc_type ?? ""} ${x.company ?? ""} ${x.reporting_period ?? ""}`.toLowerCase().includes(q.trim().toLowerCase()))), [s, q, type]);
  if (err) return <p role="alert" className="p-6 text-sm text-danger-fg">The corpus summary could not be loaded. Is the backend running?</p>;
  if (!s) return <div className="mx-auto max-w-5xl space-y-4 p-6" aria-busy="true">{[0, 1, 2].map((i) => <div key={i} className="surface h-28 animate-pulse rounded-2xl motion-reduce:animate-none" />)}</div>;

  const periods = quarterRange([...Object.values(s.sales_periods).flat(), ...Object.values(s.release_periods ?? {}).flatMap((d) => Object.keys(d))]);
  const years = [...new Set(periods.map((p) => p.slice(0, 4)))];
  const totalTypes = s.by_type.reduce((a, b) => a + b.n, 0) || 1;
  const rec = s.recall_range;
  const shownDocs = allDocs ? docs : docs.slice(0, 12);
  const gaps = allGaps ? s.gaps : s.gaps.slice(0, 5);
  const chip = "inline-flex items-center rounded-full border border-border px-2 py-0.5 text-xs";
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl space-y-5 px-4 py-6 sm:px-6">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="display text-3xl font-semibold">Corpus &amp; coverage</h1>
            <p className="mt-1 text-sm text-muted">Everything the investigator can cite. Last import {s.last_successful_import?.finished_at?.slice(0, 16).replace("T", " ") ?? "never"}{s.extraction_flags ? ` · ${s.extraction_flags} source(s) flagged for review` : ""}.</p>
          </div>
          <button type="button" onClick={() => window.dispatchEvent(new Event("ingest:open"))} className="press inline-flex min-h-10 items-center gap-2 rounded-xl bg-accent px-4 text-sm font-medium text-[color:var(--on-accent)] shadow-sm hover:brightness-110"><FileUp className="size-4" aria-hidden />Add document</button>
        </header>

        <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat icon={FileText} value={s.files.toLocaleString("en-US")} label="Documents" hint={`${s.pdf_pages.toLocaleString("en-US")} pages`} />
          <Stat icon={Search} value={s.passages.toLocaleString("en-US")} label="Searchable passages" />
          <Stat icon={TableProperties} value={`${s.tables_verified}/${s.tables}`} label="Sales tables verified" hint={`${s.sales_observations.toLocaleString("en-US")} figures read`} />
          <Stat icon={ShieldAlert} value={s.campaigns.toLocaleString("en-US")} label="Recall campaigns" hint={rec?.a ? `${rec.a.slice(0, 4)}–${rec.b?.slice(0, 4)} · ${s.dealer_notices} dealer notices` : undefined} />
        </dl>

        <Card title="Sales coverage" sub="Solid: verified quarterly figures. Soft: a release is in the corpus (text only, or just one month of the quarter). Dashed: nothing in the corpus.">
          <div className="scroll-x" tabIndex={0} role="region" aria-label="Quarterly coverage">
            <div className="min-w-[34rem]">
              <div className="ml-14 flex gap-3 text-[11px] text-muted">{years.map((y) => <span key={y} className="flex-1">{y}</span>)}</div>
              {Object.keys(s.sales_periods).sort().map((co) => (
                <div key={co} className="mt-2 flex items-center gap-3">
                  <span className="w-11 shrink-0 text-sm font-medium">{co === "ford" ? "Ford" : co === "gm" ? "GM" : co.toUpperCase()}</span>
                  <div className="flex flex-1 gap-3">{years.map((y) => (
                    <div key={y} className="flex flex-1 gap-1">{[1, 2, 3, 4].map((qn) => { const p = `${y}Q${qn}`; const has = s.sales_periods[co]?.includes(p); const rel = s.release_periods?.[co]?.[p]; const inRange = periods.includes(p);
                      return <span key={p} title={`${p}${has ? ": verified figures" : rel === "month" ? ": one monthly release only" : rel ? ": release text (not table-verified)" : inRange ? ": not in corpus" : ""}`} className={`h-6 flex-1 rounded-md ${!inRange ? "opacity-0" : has ? "bg-accent" : rel ? `bg-accent/30 ${rel === "month" ? "[background-image:repeating-linear-gradient(135deg,transparent_0_4px,var(--surface-solid,#fff)_4px_6px)]" : ""}` : "border border-dashed border-border"}`} />; })}</div>))}</div>
                </div>))}
              {s.annual_years.ford?.length ? (
                <div className="mt-2 flex items-center gap-3"><span className="w-11 shrink-0 text-xs text-muted">Annual</span>
                  <p className="text-xs text-muted">Ford full-year totals for {s.annual_years.ford.join(", ")} (from 10-K tables)</p></div>) : null}
            </div>
          </div>
        </Card>

        <Card title="What the corpus is made of" sub={`${s.by_type.length} kinds of source`}>
          <div className="flex h-3 overflow-hidden rounded-full bg-border/60" role="img" aria-label={s.by_type.map((t) => `${TYPE_LABEL[t.t] ?? t.t}: ${t.n}`).join(", ")}>
            {s.by_type.map((t, i) => <span key={t.t} className={TYPE_COLOR[i % TYPE_COLOR.length]} style={{ width: `${(t.n / totalTypes) * 100}%` }} />)}
          </div>
          <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 text-xs">{s.by_type.map((t, i) => <li key={t.t} className="flex items-center gap-1.5"><span className={`size-2.5 rounded-full ${TYPE_COLOR[i % TYPE_COLOR.length]}`} aria-hidden />{TYPE_LABEL[t.t] ?? t.t} <span className="text-muted tabular-nums">{t.n}</span></li>)}</ul>
        </Card>

        {s.gaps.length > 0 && (
          <Card title="Known gaps" sub="What the investigator cannot answer from, and why">
            <ul className="divide-y divide-border/70">{gaps.map((g, i) => (
              <li key={i} className="flex flex-wrap items-start gap-x-3 gap-y-1 py-2.5 text-sm">
                <span className="flex shrink-0 gap-1.5">{g.company && <span className={`${chip} font-medium uppercase`}>{g.company}</span>}{g.period && <span className={`${chip} text-muted tabular-nums`}>{g.period}</span>}</span>
                <span className="min-w-0 flex-1 break-words text-muted">{g.metric ? <span className="text-fg">{g.metric}: </span> : null}{g.reason}</span>
              </li>))}</ul>
            {s.gaps.length > 5 && <button type="button" onClick={() => setAllGaps((v) => !v)} aria-expanded={allGaps} className="press mt-1 flex min-h-9 items-center gap-1 text-xs font-medium text-accent"><ChevronDown className={`size-3.5 transition-transform duration-300 ${allGaps ? "rotate-180" : ""}`} aria-hidden />{allGaps ? "Show fewer" : `Show all ${s.gaps.length} gaps`}</button>}
          </Card>)}

        <Card title="Documents" sub={`${docs.length} of ${s.sources.length} shown`}>
          <div className="flex flex-wrap items-center gap-2">
            <label className="relative min-w-[12rem] flex-1"><span className="sr-only">Filter documents</span><ListChecks className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by name, company or period" className="min-h-10 w-full rounded-xl border border-border bg-bg pl-9 pr-3 text-sm placeholder:text-muted" /></label>
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Document type">
              {[["all", "All"], ...s.by_type.map((t) => [t.t, TYPE_LABEL[t.t] ?? t.t])].map(([v, l]) => (
                <button key={v} type="button" aria-pressed={type === v} onClick={() => { setType(v); setAllDocs(false); }} className={`press min-h-9 rounded-full border px-3 text-xs transition-colors ${type === v ? "border-accent bg-accent text-[color:var(--on-accent)]" : "border-border hover:bg-mint"}`}>{l}</button>))}
            </div>
          </div>
          <div className="scroll-x mt-3" tabIndex={0} role="region" aria-label="Documents">
            <table className="w-full min-w-[40rem] border-separate border-spacing-0 text-sm">
              <thead><tr>{["Document", "Company", "Type", "Period", "Published"].map((h) => <th key={h} scope="col" className="border-b border-border px-3 py-2 text-left text-xs font-medium text-muted">{h}</th>)}</tr></thead>
              <tbody>{shownDocs.map((x) => (
                <tr key={x.id} className="transition-colors hover:bg-mint/40">
                  <td className="max-w-[22rem] break-all border-b border-border/60 px-3 py-2.5"><a className="font-medium text-accent underline-offset-2 hover:underline" href={`/api/inv/sources/${x.id}/file`} target="_blank" rel="noopener noreferrer">{x.file}</a>{x.review_flags.length > 0 && <span className="ml-2 rounded-full bg-danger-bg px-1.5 py-0.5 text-[10px] text-danger-fg">needs review</span>}</td>
                  <td className="border-b border-border/60 px-3 py-2.5 uppercase text-muted">{x.company ?? "—"}</td>
                  <td className="border-b border-border/60 px-3 py-2.5 text-muted">{x.doc_type ?? TYPE_LABEL[x.source_type] ?? x.source_type}</td>
                  <td className="border-b border-border/60 px-3 py-2.5 tabular-nums text-muted">{x.reporting_period ?? "—"}</td>
                  <td className="whitespace-nowrap border-b border-border/60 px-3 py-2.5 tabular-nums">{x.publication_date ?? <span className="text-muted">unknown</span>}{x.publication_provenance === "user_supplied" && <span className="ml-1.5 text-[11px] text-muted">(entered by user)</span>}</td>
                </tr>))}
                {!shownDocs.length && <tr><td colSpan={5} className="px-3 py-6 text-center text-sm text-muted">No documents match.</td></tr>}
              </tbody>
            </table>
          </div>
          {docs.length > 12 && <button type="button" onClick={() => setAllDocs((v) => !v)} aria-expanded={allDocs} className="press mt-1 flex min-h-9 items-center gap-1 text-xs font-medium text-accent"><ChevronDown className={`size-3.5 transition-transform duration-300 ${allDocs ? "rotate-180" : ""}`} aria-hidden />{allDocs ? "Show fewer" : `Show all ${docs.length}`}</button>}
        </Card>
      </div>
    </div>
  );
}
