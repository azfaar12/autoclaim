"use client";
import { ChevronDown } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";

export const pretty = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
export const isNum = (v: unknown) => typeof v === "number" || (typeof v === "string" && /^-?\d[\d,]*(\.\d+)?%?$/.test(v.trim()));
export const num = (v: unknown) => (typeof v === "number" ? v : parseFloat(String(v).replace(/[,%]/g, "")));
export const IDENT = /^(year|quarter|month|period|rank|#)$/i;          // numeric-looking labels that must not get thousands separators or bars
const fmtNum = (v: unknown, col: string) => {
  if (v == null || v === "") return "—";
  if (!isNum(v)) return String(v);
  if (IDENT.test(col)) return String(v);
  const n = num(v);
  return Number.isInteger(n) ? n.toLocaleString("en-US") : n.toLocaleString("en-US", { maximumFractionDigits: 1 });
};

/** Column order for display: identifying columns (year, quarter, month...) first, then text columns, then numbers. The database may return keys in any order. */
export function orderCols(cols: string[], rows: Record<string, unknown>[]): string[] {
  const numeric = (c: string) => rows.every((r) => r[c] == null || isNum(r[c]));
  const rank = (c: string) => (IDENT.test(c) && !/^(rank|#)$/i.test(c) ? 0 : !numeric(c) && !/^(type|status|kind)$/i.test(c) ? 1 : /^(type|status|kind)$/i.test(c) ? 2 : 3);
  return cols.map((c, i) => ({ c, i })).sort((a, b) => rank(a.c) - rank(b.c) || a.i - b.i).map((x) => x.c);
}

/** A readable data table: sentence-case headers, right-aligned tabular numbers, a magnitude bar on the main numeric column, the peak row quietly highlighted,
 *  long tables folded to ten rows, horizontal scroll with an edge fade on narrow screens. */
/** The query behind a table: a quiet strip joined to the table's bottom edge, closed by default. */
export function QueryFoot({ sql }: { sql: string }) {
  return (
    <details className="group border-t border-border text-xs">
      <summary className="press flex min-h-9 cursor-pointer select-none list-none items-center gap-1.5 px-4 text-muted hover:text-fg marker:hidden [&::-webkit-details-marker]:hidden">
        <ChevronDown className="size-3.5 -rotate-90 transition-transform duration-300 group-open:rotate-0 motion-reduce:transition-none" aria-hidden />Show query
      </summary>
      <pre className="scroll-x mx-4 mb-3 whitespace-pre rounded-lg bg-bg p-3 leading-relaxed" tabIndex={0}>{sql}</pre>
    </details>
  );
}

export function DataTable({ title, rows, note, bare, foot }: { title?: string; rows: Record<string, unknown>[]; note?: string; bare?: boolean; foot?: ReactNode }) {
  const cols = useMemo(() => orderCols(Object.keys(rows[0] ?? {}).filter((c) => rows.every((r) => typeof r[c] !== "object" || r[c] === null)), rows), [rows]);
  const numeric = useMemo(() => cols.filter((c) => !IDENT.test(c) && rows.every((r) => r[c] == null || isNum(r[c]))), [cols, rows]);
  const barCol = numeric.find((c) => /affected|vehicles|estimate|units|total|value|sales/i.test(c)) ?? numeric[0];
  const max = barCol ? Math.max(...rows.map((r) => Math.abs(num(r[barCol]) || 0)), 1) : 1;
  const peak = barCol ? rows.reduce((m, r, i) => ((num(r[barCol]) || 0) > (num(rows[m][barCol]) || 0) ? i : m), 0) : -1;
  const [all, setAll] = useState(false);
  const fold = rows.length > 12 && !all;
  const shown = fold ? rows.slice(0, 10) : rows;
  const first = cols[0];
  return (
    <figure className={bare ? "overflow-hidden" : "surface overflow-hidden rounded-2xl"}>
      {!bare && (title || rows.length > 10) && (
        <figcaption className="flex items-baseline justify-between gap-3 border-b border-border px-4 py-2.5">
          <span className="headline text-sm font-semibold">{title}</span>
          <span className="shrink-0 text-xs text-muted">{rows.length} rows</span>
        </figcaption>)}
      <div className="relative">
        <div className="scroll-x" tabIndex={0} role="region" aria-label={title ?? "Table"}>
          <table className="w-full min-w-[26rem] border-separate border-spacing-0 text-sm">
            <thead>
              <tr>{cols.map((c) => (
                <th key={c} scope="col" className={`sticky top-0 border-b border-border bg-mint/50 px-4 py-2 text-xs font-medium text-muted ${numeric.includes(c) ? "text-right" : "text-left"}`}>{pretty(c)}</th>))}
                {barCol && <th scope="col" className="w-28 border-b border-border bg-mint/50 px-2 py-2"><span className="sr-only">Relative size</span></th>}
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <tr key={i} className={`group transition-colors hover:bg-mint/40 ${i === peak ? "bg-accent/[0.07]" : ""}`}>
                  {cols.map((c) => {
                    const v = r[c]; const isTag = /^(type|status|kind)$/i.test(c);
                    return (
                      <td key={c} className={`border-b border-border/60 px-4 py-2.5 align-middle ${c === first ? "font-medium" : ""} ${numeric.includes(c) ? "text-right tabular-nums" : "text-left"} ${numeric.includes(c) && c !== barCol ? "text-muted" : ""}`}>
                        {isTag && v != null ? <span className="rounded-full border border-border bg-card px-2 py-0.5 text-xs text-muted">{String(v)}</span> : fmtNum(v, c)}
                      </td>);
                  })}
                  {barCol && (
                    <td className="border-b border-border/60 px-2 py-2.5" aria-hidden>
                      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-border/60">
                        <div className={`h-full rounded-full ${i === peak ? "bg-accent" : "bg-accent/45"}`} style={{ width: `${Math.max(2, (Math.abs(num(r[barCol]) || 0) / max) * 100)}%` }} />
                      </div>
                    </td>)}
                </tr>))}
            </tbody>
          </table>
        </div>
        <span className="pointer-events-none absolute inset-y-0 right-0 w-6 bg-gradient-to-l from-[var(--card)] to-transparent sm:hidden" aria-hidden />
      </div>
      {rows.length > 12 && (
        <button type="button" onClick={() => setAll((v) => !v)} aria-expanded={all} className="press flex min-h-10 w-full items-center justify-center gap-1.5 border-t border-border text-xs font-medium text-accent hover:bg-mint/40">
          <ChevronDown className={`size-3.5 transition-transform duration-300 ${all ? "rotate-180" : ""}`} aria-hidden />{all ? "Show fewer rows" : `Show all ${rows.length} rows`}
        </button>)}
      {note && <p className="border-t border-border px-4 py-2 text-xs text-muted">{note}</p>}
      {foot}
    </figure>
  );
}
