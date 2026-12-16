"use client";
import { Download } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { CartesianGrid, Bar, BarChart, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { formatValue } from "@/lib/format";
import type { DataBlock as Block, ValueMap } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "./ui/button";

// Fixed palette by stable country order; shape and dash vary too so colour is never the only cue.
export const PALETTE = ["#2563eb", "#e8590c", "#0f9d58", "#a21caf", "#ca8a04", "#0891b2", "#dc2626", "#4b5563", "#7c3aed", "#16a34a", "#db2777", "#92400e"];
const DASH = ["", "6 3", "2 3", "10 3 2 3"];
const SHAPES = ["circle", "square", "triangle", "diamond"] as const;

function Mark({ shape, x, y, color }: { shape: (typeof SHAPES)[number]; x: number; y: number; color: string }) {
  if (shape === "square") return <rect x={x - 3.5} y={y - 3.5} width={7} height={7} fill={color} />;
  if (shape === "triangle") return <path d={`M${x} ${y - 4.5} L${x + 4.5} ${y + 3.5} L${x - 4.5} ${y + 3.5} Z`} fill={color} />;
  if (shape === "diamond") return <path d={`M${x} ${y - 4.5} L${x + 4.5} ${y} L${x} ${y + 4.5} L${x - 4.5} ${y} Z`} fill={color} />;
  return <circle cx={x} cy={y} r={3.5} fill={color} />;
}

const axisFmt = (b: Block) => (v: number) => b.indicator.unit_type === "percent" ? `${v}%` : Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(v);

export function csvOf(b: Block) {
  const q = (s: string) => `"${s.replace(/"/g, '""')}"`;
  const lines = ["indicator_code,indicator,unit,iso3,country,year,value"];
  for (const r of b.rows) lines.push([b.indicator.code, q(b.indicator.label), q(b.indicator.unit), r.iso3, q(r.name), r.year, r.value ?? ""].join(","));
  return lines.join("\n");
}

export function DataBlockView({ block, values, highlight }: { block: Block; values: ValueMap; highlight: { id: string; n: number } | null }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const ref = useRef<HTMLDivElement>(null);
  const { indicator: ind } = block;
  const fmt = (v: number | null) => (v === null ? "—" : formatValue(v, ind.unit_type, ind.unit));
  const years = useMemo(() => [...new Set(block.rows.map((r) => r.year))].sort((a, b) => a - b), [block]);
  const cell = useMemo(() => new Map(block.rows.map((r) => [`${r.iso3}:${r.year}`, r])), [block]);
  const pivot = useMemo(() => years.map((y) => ({ year: y, ...Object.fromEntries(block.countries.map((c) => [c.iso3, cell.get(`${c.iso3}:${y}`)?.value ?? null])) })), [years, block, cell]);
  const missingAny = Object.entries(block.missing).filter(([, m]) => m.length);

  // clicking a verified chip switches to the table (if needed) and flashes the row
  useEffect(() => {
    if (!highlight) return;
    if (block.rows.some((r) => r.id === highlight.id)) setView("table");
  }, [highlight, block]);
  useEffect(() => {
    if (!highlight) return;
    const cellEl = ref.current?.querySelector<HTMLElement>(`[data-vid="${highlight.id}"]`);
    const el = (cellEl?.closest("tr") as HTMLElement | null) ?? cellEl;
    if (el) { el.scrollIntoView({ block: "nearest", behavior: "smooth" }); el.classList.remove("hl"); void el.offsetWidth; el.classList.add("hl"); }
  }, [highlight, view]);

  const download = () => {
    const url = URL.createObjectURL(new Blob([csvOf(block)], { type: "text/csv" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `${ind.code}_${block.years[0]}-${block.years[1]}.csv` });
    a.click(); URL.revokeObjectURL(url);
  };
  const title = `${ind.label}`;
  const period = block.years[0] === block.years[1] ? `${block.years[0]}` : `${block.years[0]}–${block.years[1]}`;

  return (
    <section ref={ref} aria-label={`${title} data`} className="mt-3 rounded-xl border border-border bg-bg">
      <header className="flex flex-wrap items-start justify-between gap-2 border-b border-border p-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">{title}</h3>
          <p className="text-xs text-muted">{ind.unit} · {period} · <a className="underline" href={ind.source_url} target="_blank" rel="noreferrer">World Bank source</a></p>
        </div>
        <div className="flex gap-1.5">
          {block.kind !== "stat" && (
            <div role="group" aria-label="View" className="flex rounded-lg border border-border p-0.5">
              {(["chart", "table"] as const).map((v) => (
                <button key={v} aria-pressed={view === v} onClick={() => setView(v)} className={cn("min-h-8 rounded-md px-3 text-xs font-medium capitalize", view === v ? "bg-fg text-bg" : "hover:bg-card")}>{v}</button>
              ))}
            </div>
          )}
          <Button size="sm" variant="outline" onClick={download}><Download className="size-3.5" aria-hidden />CSV</Button>
        </div>
      </header>
      <div className="p-3">
        {block.kind === "stat" ? (
          <div className="py-2"><div className="text-4xl font-bold" data-vid={block.rows[0]?.id ?? undefined}>{fmt(block.rows[0]?.value ?? null)}</div>
            <div className="text-sm text-muted">{block.countries[0].name}, {block.years[0]}</div></div>
        ) : view === "chart" ? (
          <div className="h-64 w-full sm:h-72">
            <ResponsiveContainer width="100%" height="100%">
              {block.kind === "line" ? (
                <LineChart data={pivot} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="year" tick={{ fontSize: 11, fill: "var(--muted)" }} />
                  <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} tickFormatter={axisFmt(block)} width={48} />
                  <Tooltip formatter={(v: any, n: any) => [fmt(v as number | null), block.countries.find((c) => c.iso3 === n)?.name ?? n]} contentStyle={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }} />
                  <Legend formatter={(v) => block.countries.find((c) => c.iso3 === v)?.name ?? v} wrapperStyle={{ fontSize: 12 }} />
                  {block.countries.map((c, i) => (
                    <Line key={c.iso3} type="monotone" dataKey={c.iso3} stroke={PALETTE[i % 12]} strokeWidth={2} strokeDasharray={DASH[i % 4]} connectNulls={false} isAnimationActive={false}
                      dot={(p: any) => p.value == null ? <g key={p.key} /> : <Mark key={p.key} shape={SHAPES[i % 4]} x={p.cx} y={p.cy} color={PALETTE[i % 12]} />} />
                  ))}
                </LineChart>
              ) : (
                <BarChart data={block.countries.map((c, i) => ({ name: c.name, value: cell.get(`${c.iso3}:${years[0]}`)?.value ?? null, i }))} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="name" tick={{ fontSize: 11, fill: "var(--muted)" }} interval={0} />
                  <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} tickFormatter={axisFmt(block)} width={48} />
                  <Tooltip formatter={(v: any) => [fmt(v as number | null), ind.label]} contentStyle={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }} />
                  <Bar dataKey="value" isAnimationActive={false} shape={(p: any) => <rect x={p.x} y={p.y} width={p.width} height={p.height} fill={PALETTE[p.i % 12]} stroke="var(--fg)" strokeWidth={1} />} />
                </BarChart>
              )}
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="scroll-x" tabIndex={0} role="region" aria-label="Data table">
            <table className="w-full min-w-max border-collapse text-sm">
              <thead><tr className="border-b border-border text-left text-xs text-muted">
                <th scope="col" className="py-1.5 pr-3 font-medium">{block.kind === "bar" ? "Country" : "Year"}</th>
                {block.kind === "bar" ? <th scope="col" className="px-2 text-right font-medium">{years[0]}</th> : block.countries.map((c, i) => (
                  <th key={c.iso3} scope="col" className="px-2 text-right font-medium"><span className="mr-1 inline-block size-2 rounded-full align-middle" style={{ background: PALETTE[i % 12] }} aria-hidden />{c.name}</th>))}
              </tr></thead>
              <tbody>
                {block.kind === "bar" ? block.countries.map((c) => { const r = cell.get(`${c.iso3}:${years[0]}`); return (
                  <tr key={c.iso3} className="border-b border-border/60" data-vid={r?.id ?? undefined}><th scope="row" className="py-1.5 pr-3 text-left font-normal">{c.name}</th><td className="px-2 text-right tabular-nums">{fmt(r?.value ?? null)}</td></tr>); })
                : years.slice().reverse().map((y) => (
                  <tr key={y} className="border-b border-border/60"><th scope="row" className="py-1.5 pr-3 text-left font-normal tabular-nums">{y}</th>
                    {block.countries.map((c) => { const r = cell.get(`${c.iso3}:${y}`); return <td key={c.iso3} data-vid={r?.id ?? undefined} className="px-2 text-right tabular-nums">{fmt(r?.value ?? null)}</td>; })}</tr>))}
              </tbody>
            </table>
          </div>
        )}
        {missingAny.length > 0 && (
          <p className="mt-2 text-xs text-muted">Missing years: {missingAny.map(([i, m]) => `${block.countries.find((c) => c.iso3 === i)?.name} (${m.length > 6 ? `${m.slice(0, 3).join(", ")} … ${m.at(-1)}` : m.join(", ")})`).join("; ")}. Shown as gaps in the chart and “—” in the table.</p>
        )}
        {block.analyses.map((a, k) => (
          <div key={k} className="mt-4">
            <h4 className="text-xs font-semibold">{a.title}</h4>
            <div className="scroll-x mt-1" tabIndex={0} role="region" aria-label={a.title}>
              <table className="w-full min-w-max border-collapse text-sm">
                <thead><tr className="border-b border-border text-left text-xs text-muted">{a.columns.map((c) => <th key={c} scope="col" className="py-1 pr-3 font-medium">{c}</th>)}</tr></thead>
                <tbody>{a.rows.map((r) => (
                  <tr key={r.key} className="border-b border-border/60" data-vid={r.cells.find((c) => c.id === highlight?.id)?.id}>
                    {r.cells.map((c, j) => <td key={j} data-vid={c.id} className="py-1.5 pr-3 tabular-nums">{c.text}</td>)}</tr>))}
                </tbody>
              </table>
            </div>
            {a.note && <p className="mt-1 text-xs text-muted">{a.note}</p>}
          </div>
        ))}
      </div>
    </section>
  );
}
