"use client";
import { ChevronDown } from "lucide-react";
import { useMemo, useState } from "react";
import { splitAnswer, type InvClaim, type InvEvidence, type InvPayload, type InvTable } from "@/lib/investigator";
import { ChartCard, ForecastChart, chartSpec } from "./charts";
import { DataTable } from "./data-table";
import { EvidenceDrawer } from "./evidence-drawer";

const STATUS: Record<InvClaim["status"], { label: string; cls: string }> = {
  measured: { label: "Measured", cls: "bg-verified-bg text-verified-fg border-verified-bd" },
  projection: { label: "Estimate", cls: "bg-mint/50 text-fg border-border" },
  attributed_by_company: { label: "Company-attributed", cls: "bg-card text-fg border-border" },
  contextual: { label: "Context only", cls: "bg-card text-muted border-border" },
  unsupported: { label: "Not established", cls: "bg-danger-bg text-danger-fg border-transparent" },
};
const fmt = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 1 });
const signed = (n: number) => (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: 1 });
const label = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

function ScopeChips({ scope }: { scope: InvPayload["scope"] }) {
  const items = Object.entries(scope).filter(([, v]) => v && (!Array.isArray(v) || v.length));
  return (
    <dl className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {items.map(([k, v]) => (<div key={k} className="flex gap-1"><dt className="text-muted">{label(k)}:</dt><dd className="font-medium">{Array.isArray(v) ? v.join("; ") : String(v)}</dd></div>))}
    </dl>
  );
}

function Contribution({ rows, onEv, bare }: { rows: any[]; onEv: (id: string) => void; bare?: boolean }) {
  const max = Math.max(...rows.map((r) => Math.abs(r.diff)), 1);
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, 8);
  const th = "sticky top-0 border-b border-border bg-mint/50 px-3 py-2 text-xs font-medium text-muted";
  return (
    <figure className={bare ? "overflow-hidden" : "surface overflow-hidden rounded-2xl"}>
      <div className="scroll-x" tabIndex={0} role="region" aria-label="Change by model">
        <table className="w-full min-w-[36rem] border-separate border-spacing-0 text-sm">
          <thead><tr>
            <th className={`${th} w-10 text-left`}>#</th><th className={`${th} text-left`}>Model</th><th className={`${th} text-right`}>Q2</th><th className={`${th} text-right`}>Q3</th>
            <th className={`${th} text-right`}>Change</th><th className={`${th} text-right`}>Share of net</th><th className={`${th} w-28`}><span className="sr-only">Direction</span></th><th className={`${th} text-left`}>Sources</th>
          </tr></thead>
          <tbody>{shown.map((r) => (
            <tr key={r.model} className="transition-colors hover:bg-mint/40">
              {[
                <td key="r" className="border-b border-border/60 px-3 py-2.5 text-muted">{r.rank ?? ""}</td>,
                <td key="m" className="border-b border-border/60 px-3 py-2.5 font-medium">{r.model}</td>,
                <td key="a" className="border-b border-border/60 px-3 py-2.5 text-right tabular-nums text-muted">{fmt(r.q2)}</td>,
                <td key="b" className="border-b border-border/60 px-3 py-2.5 text-right tabular-nums text-muted">{fmt(r.q3)}</td>,
                <td key="d" className={`border-b border-border/60 px-3 py-2.5 text-right font-semibold tabular-nums ${r.diff < 0 ? "" : "text-verified-fg"}`}>{signed(r.diff)}</td>,
                <td key="s" className="border-b border-border/60 px-3 py-2.5 text-right tabular-nums text-muted">{r.share_of_net_pct == null ? "—" : `${fmt(r.share_of_net_pct)}%`}</td>,
                <td key="g" className="border-b border-border/60 px-3 py-2.5" aria-hidden><div className="h-1.5 w-24 overflow-hidden rounded-full bg-border/60"><div className={`h-full rounded-full ${r.diff < 0 ? "bg-accent" : "bg-verified-bd"}`} style={{ width: `${Math.max(2, (Math.abs(r.diff) / max) * 100)}%` }} /></div></td>,
                <td key="e" className="whitespace-nowrap border-b border-border/60 px-3 py-1.5">{(r.evidence as string[] | undefined)?.map((e, i) => (<button key={`${e}-${i}`} onClick={() => onEv(e)} className="press min-h-8 min-w-8 rounded-lg px-1.5 text-xs text-accent underline-offset-2 hover:bg-mint hover:underline" aria-label={`Source ${i + 1} for ${r.model}`}>{i === 0 ? "Q2" : "Q3"}</button>))}</td>,
              ]}
            </tr>))}</tbody>
        </table>
      </div>
      {rows.length > 8 && <button type="button" onClick={() => setAll((v) => !v)} aria-expanded={all} className="press flex min-h-10 w-full items-center justify-center gap-1.5 border-t border-border text-xs font-medium text-accent hover:bg-mint/40"><ChevronDown className={`size-3.5 transition-transform duration-300 ${all ? "rotate-180" : ""}`} aria-hidden />{all ? "Show fewer models" : `Show all ${rows.length} models`}</button>}
    </figure>
  );
}

function GenericTable({ t, onEv, plain }: { t: InvTable; onEv: (id: string) => void; plain?: boolean }) {
  if (t.branches) return null;
  const rows = t.rows as any[] | undefined;
  if (rows?.length && "model" in rows[0] && "diff" in rows[0] && "q2" in rows[0] && "q3" in rows[0]) {
    const crows = rows.map((r) => ({ model: r.model, change: r.diff, q2: r.q2, q3: r.q3, share_of_net_pct: r.share_of_net_pct }));
    if (chartSpec(crows)) return <ChartCard title={(t.title as string) ?? "Details"} rows={crows} table={<Contribution rows={rows} onEv={onEv} bare />} />;
    return <div><h3 className="headline mb-2 text-sm font-semibold">{(t.title as string) ?? "Details"}</h3><Contribution rows={rows} onEv={onEv} /></div>;
  }
  if (t.title === "Query used" && typeof rows?.[0]?.sql === "string")
    return (<details className="group rounded-2xl border border-border bg-card px-4 py-2.5 text-sm"><summary className="press cursor-pointer select-none list-none font-medium text-muted marker:hidden [&::-webkit-details-marker]:hidden">Show the query that produced this table</summary>
      <pre className="scroll-x mt-2 whitespace-pre rounded-lg bg-bg p-3 text-xs leading-relaxed" tabIndex={0}>{rows[0].sql}</pre></details>);
  const rest = Object.entries(t).filter(([k]) => k !== "title");
  const hasTable = rest.some(([, v]) => Array.isArray(v) && v.length && typeof v[0] === "object");
  return (
    <div className="space-y-2 text-sm">
      {!hasTable && <h3 className="headline text-sm font-semibold">{(t.title as string) ?? "Details"}</h3>}
      {rest.map(([k, v]) => {
        if (Array.isArray(v) && v.length && typeof v[0] === "string") return (<div key={k}><h4 className="text-xs font-medium text-muted">{label(k)}</h4><ul className="mt-0.5 list-disc pl-5">{v.map((x: string, i: number) => <li key={`${i}-${x}`} className="break-words">{x}</li>)}</ul></div>);
        if (Array.isArray(v) && v.length && typeof v[0] === "object") {
          const rws = v as Record<string, unknown>[], ttl = k === "rows" ? (t.title as string | undefined) : label(k);
          return chartSpec(rws) && !plain ? <ChartCard key={k} title={ttl} rows={rws} table={<DataTable bare rows={rws} />} /> : <DataTable key={k} title={ttl} rows={rws} />;
        }
        if (typeof v === "string" || typeof v === "number") return (<p key={k}><span className="text-muted">{label(k)}: </span>{String(v)}</p>);
        return null;
      })}
    </div>
  );
}

export function AnswerView({ p, onFollowup, canAct, followups }: { p: InvPayload; onFollowup: (q: string) => void; canAct: boolean; followups: string[] }) {
  const [open, setOpen] = useState<InvEvidence | null>(null);
  const [findingsOpen, setFindingsOpen] = useState(false);
  const order = useMemo(() => Object.keys(p.evidence), [p.evidence]);
  const { heading, body } = splitAnswer(p.direct_answer);
  const show = (id: string) => { const e = p.evidence[id]; if (e) setOpen(e); };
  const tables = p.tables.filter((t) => !t.branches);
  const estTable = tables.find((t) => Array.isArray(t.rows) && (t.rows as Record<string, unknown>[])[0] && "estimate" in (t.rows as Record<string, unknown>[])[0] && "low" in (t.rows as Record<string, unknown>[])[0]);
  const histTable = tables.find((t) => Array.isArray(t.rows) && (t.rows as Record<string, unknown>[])[0] && "vehicles" in (t.rows as Record<string, unknown>[])[0] && "quarter" in (t.rows as Record<string, unknown>[])[0]);
  return (
    <article aria-label="Investigation result">
      {p.meta?.interpreted_as && <p className="mb-1 text-xs text-muted">Understood as: {p.meta.interpreted_as}</p>}
      {heading && <h2 className="headline text-lg font-semibold">{heading}</h2>}
      {body && (p.summary?.source !== "model" || !heading) && <p className="mt-2 max-w-[68ch] text-sm leading-relaxed">{body}</p>}
      {p.summary?.source === "model" && (
        <section className="mt-3 rounded-xl surface p-3" aria-label="Summary">
          <p className="whitespace-pre-wrap text-sm">{p.summary.text}</p>
          <p className="mt-1 text-[11px] text-muted">AI-written summary ({p.summary.model}); every figure in it was checked against the verified result below.</p>
        </section>)}
      {p.sections && p.sections.length > 0 && (
        <div className="mt-4 space-y-3" aria-label="Details">
          {p.sections.map((s) => (
            <section key={s.heading} className="max-w-[68ch]">
              <h3 className="headline text-sm font-semibold">{s.heading}</h3>
              <p className={`mt-0.5 text-sm leading-relaxed ${/^how to read/i.test(s.heading) ? "text-muted" : ""}`}>{s.text}</p>
            </section>))}
        </div>)}
      <div className="rise">
      {Object.values(p.scope).some((v) => v && (!Array.isArray(v) || v.length)) && <ScopeChips scope={p.scope} />}
      {tables.map((t, i) => {
        const rws = t.rows as Record<string, unknown>[] | undefined;
        const isEst = !!rws?.[0] && "estimate" in rws[0] && "low" in rws[0], isHist = !!rws?.[0] && "vehicles" in rws[0] && "quarter" in rws[0];
        const paired = !!estTable && !!histTable && (isEst || isHist);
        return (<section key={i} className="mt-5 space-y-3">
          {paired && isEst && <ForecastChart title="Ford U.S. sales: reported quarters and estimate" history={histTable!.rows as Record<string, unknown>[]} estimate={estTable!.rows as Record<string, unknown>[]} />}
          <GenericTable t={t} onEv={show} plain={paired} />
        </section>);
      })}
      {p.gaps.length > 0 && (
        <section className="mt-5 rounded-xl surface p-3" aria-label="What the evidence does not establish">
          <h3 className="text-sm font-semibold">What the evidence does not establish</h3>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">{p.gaps.map((g, i) => <li key={`${i}-${g}`} className="break-words">{g}</li>)}</ul>
        </section>)}
      {p.claims.length > 0 && <section className="mt-5 border-t border-border pt-3" aria-label="Findings">
        <h3 className="text-sm font-semibold"><button type="button" onClick={() => setFindingsOpen((v) => !v)} aria-expanded={findingsOpen} aria-controls="findings-body"
          className="flex min-h-9 w-full items-center gap-1.5 rounded-lg text-left hover:text-accent">
          <ChevronDown className={`size-4 shrink-0 transition-transform duration-300 motion-reduce:transition-none ${findingsOpen ? "" : "-rotate-90"}`} aria-hidden />Findings<span className="font-normal text-muted">({p.claims.length})</span></button></h3>
        <div id="findings-body" className="fold" data-open={findingsOpen} aria-hidden={!findingsOpen} inert={!findingsOpen}><div>
        <ul className="mt-2 space-y-3 pb-1">
          {p.claims.map((c, i) => {
            const s = STATUS[c.status] ?? STATUS.contextual;
            const d = c.derived.map((id) => p.derived[id]).filter(Boolean);
            return (
              <li key={i} className="text-sm">
                <span className={`mr-2 inline-block rounded-full border px-2 py-0.5 text-[11px] font-medium ${s.cls}`}>{s.label}</span>
                <span className="break-words">{c.text}</span>
                <span className="ml-1 whitespace-nowrap">{[...new Set(c.evidence)].slice(0, 4).map((e) => (<button key={e} onClick={() => show(e)} className="mx-0.5 inline-flex min-h-8 min-w-8 items-center justify-center rounded text-xs font-medium underline" aria-label={`Open source ${order.indexOf(e) + 1}`}>[{order.indexOf(e) + 1}]</button>))}</span>
                {d.length > 0 && (<details className="mt-1 text-xs text-muted"><summary className="min-h-8 cursor-pointer">Show calculation</summary>
                  {d.map((x) => (<p key={x.id} className="mt-0.5 break-words"><span className="font-mono">{x.operation}</span> = <span className="font-medium text-fg">{x.display}</span> {x.unit && `(${x.unit})`} — inputs: {[...new Set(x.inputs)].map((e) => (<button key={e} onClick={() => show(e)} className="mr-1 min-h-8 underline">[{order.indexOf(e) + 1}]</button>))}</p>))}</details>)}
              </li>);
          })}
        </ul>
        </div></div>
      </section>}
      {followups.length > 0 && canAct && (
        <div className="mt-3 flex flex-wrap gap-2" aria-label="Suggested follow-ups">{[...new Set(followups)].map((f) => <button key={f} onClick={() => onFollowup(f)} className="min-h-9 rounded-full border border-border px-3 text-left text-xs hover:bg-card">{f}</button>)}</div>)}
      </div>
      {open && <EvidenceDrawer ev={open} onClose={() => setOpen(null)} />}
    </article>
  );
}
