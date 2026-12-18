"use client";
import { BarChart3, Table2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { IDENT, isNum, num, orderCols, pretty } from "./data-table";

/* Charts are drawn as plain SVG so they inherit the app's tokens in light and dark.
 * One emphasised mark in the accent hue, the rest tinted (emphasis, not rainbow). Declines/increases use the validated blue/orange diverging pair.
 * Every chart has a table twin (the Chart | Table toggle), direct labels where they fit, and a hover tooltip. */

type Row = Record<string, unknown>;
type Kind = "bars" | "columns" | "line" | "diverging";
export interface Spec { label: string; measures: string[]; measure: string; allTime: boolean; sortedAsc: boolean }

const NOT_MEASURE = /^(rank|#|id)$/i;
const DELTA = /(^|_)(diff|change|delta)($|_)/i;
const PREFER = /diff|change|affected|vehicles|estimate|units|value|sales|total|campaigns|count/i;

function timeKey(v: unknown): number | null {
  const s = String(v).trim();
  let m: RegExpExecArray | null;
  if ((m = /^(\d{4})$/.exec(s))) return +m[1];
  if ((m = /^(\d{4})\s*-?\s*Q([1-4])$/i.exec(s))) return +m[1] + (+m[2] - 1) / 4;
  if ((m = /^Q([1-4])\s*-?\s*(\d{4})$/i.exec(s))) return +m[2] + (+m[1] - 1) / 4;
  if ((m = /^(\d{4})-(\d{2})$/.exec(s))) return +m[1] + (+m[2] - 1) / 12;
  return null;
}

export function chartSpec(rows: Row[]): Spec | null {
  if (rows.length < 2 || rows.length > 400) return null;
  const cols = orderCols(Object.keys(rows[0]).filter((c) => rows.every((r) => typeof r[c] !== "object" || r[c] === null)), rows);
  const label = cols.find((c) => !NOT_MEASURE.test(c));
  if (!label) return null;
  const measures = cols.filter((c) => c !== label && !IDENT.test(c) && !NOT_MEASURE.test(c) && rows.some((r) => r[c] != null) && rows.every((r) => r[c] == null || isNum(r[c])) && new Set(rows.map((r) => num(r[c]))).size > 1);   // a column that repeats one value (a total beside each row) is not a series
  if (!measures.length) return null;
  const keys = rows.map((r) => timeKey(r[label]));
  const allTime = keys.every((k) => k !== null);
  const sortedAsc = allTime && keys.every((k, i) => i === 0 || (k as number) >= (keys[i - 1] as number));
  const first = measures.find((m) => DELTA.test(m)) ?? measures.find((m) => PREFER.test(m)) ?? measures[0];
  const vals = rows.map((r) => num(r[first]));
  if (new Set(vals).size < 2) return null;                       // a flat series says nothing
  return { label, measures: measures.slice(0, 6), measure: first, allTime, sortedAsc };
}

const kindOf = (s: Spec, n: number, measure: string): Kind =>
  DELTA.test(measure) ? "diverging" : s.allTime && s.sortedAsc && n >= 3 ? (n <= 24 ? "columns" : "line") : "bars";

/* ---------- formatting ---------- */
const full = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: Math.abs(v) < 10 && !Number.isInteger(v) ? 2 : 1 });
const tick = (v: number) => (Math.abs(v) >= 1000 ? new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v) : full(v));
const compact = (v: number) => (Math.abs(v) >= 10000 ? new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v) : full(v));
const cell = (v: unknown, col: string) => (v == null || v === "" ? "—" : IDENT.test(col) ? String(v) : isNum(v) ? full(num(v)) : String(v));

function niceTicks(lo: number, hi: number, n = 4): number[] {
  const span = hi - lo || 1, raw = span / n, mag = 10 ** Math.floor(Math.log10(raw)), f = raw / mag;
  const step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
  const out: number[] = [];
  for (let v = Math.floor(lo / step) * step; v <= Math.ceil(hi / step) * step + step / 2; v += step) out.push(+v.toFixed(10));
  return out;
}

/** A bar with only its data end rounded (4px), anchored square to the baseline. */
function endRounded(x: number, y: number, w: number, h: number, r: number, side: "top" | "bottom" | "left" | "right"): string {
  r = Math.max(0, Math.min(r, w / 2, h / 2));
  if (side === "right") return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h - r}Q${x + w},${y + h} ${x + w - r},${y + h}H${x}Z`;
  if (side === "left") return `M${x + w},${y}H${x + r}Q${x},${y} ${x},${y + r}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w}Z`;
  if (side === "top") return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  return `M${x},${y}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w - r}Q${x + w},${y + h} ${x + w},${y + h - r}V${y}Z`;
}

function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const set = () => setW(Math.max(280, Math.floor(el.clientWidth || 640)));
    set();
    const ro = new ResizeObserver(set); ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

interface TipState { x: number; y: number; i: number }
function useTip() {
  const [tip, setTip] = useState<TipState | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const at = (i: number) => (e: React.PointerEvent) => {
    const b = wrap.current?.getBoundingClientRect(); if (!b) return;
    setTip({ x: e.clientX - b.left, y: e.clientY - b.top, i });
  };
  return { tip, setTip, wrap, at };
}

function Tip({ tip, width, title, lines }: { tip: TipState; width: number; title: string; lines: [string, string][] }) {
  const left = Math.min(Math.max(4, tip.x + 14), Math.max(4, width - 240));
  return (
    <div role="presentation" className="surface pointer-events-none absolute z-10 min-w-40 max-w-[230px] rounded-xl px-3 py-2 text-xs" style={{ left, top: tip.y + 16 }}>
      <p className="font-semibold">{title}</p>
      <dl className="mt-1 space-y-0.5">{lines.map(([k, v]) => (<div key={k} className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="tabular-nums font-medium">{v}</dd></div>))}</dl>
    </div>
  );
}

const rowLines = (r: Row, measures: string[]): [string, string][] => measures.map((m) => [pretty(m), cell(r[m], m)]);

/* ---------- horizontal bars (ranked) and diverging bars ---------- */
function Bars({ rows, spec, measure, diverging }: { rows: Row[]; spec: Spec; measure: string; diverging: boolean }) {
  const [ref, w] = useWidth();
  const { tip, setTip, wrap, at } = useTip();
  const data = rows.slice(0, 12);
  const vals = data.map((r) => num(r[measure]) || 0);
  const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  const peak = vals.reduce((m, v, i) => (Math.abs(v) > Math.abs(vals[m]) ? i : m), 0);
  const rowH = 34, barH = 14, top = 6, axis = data.length > 8 ? 22 : 6;
  const maxLabel = Math.max(...data.map((r) => String(r[spec.label]).length));
  const labelW = Math.min(Math.round(w * 0.38), Math.max(64, Math.round(maxLabel * 6.9) + 6));
  const valW = 58;
  const x0 = labelW + 12 + (lo < 0 ? valW : 0), x1 = w - (hi > 0 ? valW : 8);
  const sx = (v: number) => x0 + ((v - lo) / (hi - lo || 1)) * (x1 - x0);
  const zero = sx(0);
  const H = top + data.length * rowH + axis;
  const ticks = data.length > 8 ? niceTicks(lo, hi, 4).filter((t) => t >= lo - 1e-9 && t <= hi + 1e-9) : [];
  const maxCh = Math.floor((labelW - 2) / 6.7);
  const trunc = (s: string) => (s.length > maxCh ? s.slice(0, Math.max(1, maxCh - 1)) + "…" : s);
  const summary = `Bar chart of ${pretty(measure)} by ${pretty(spec.label)}. Highest: ${data[peak][spec.label]}, ${full(vals[peak])}.`;
  return (
    <div ref={wrap} className="relative" onPointerLeave={() => setTip(null)}>
      <div ref={ref}>
        <svg width={w} height={H} role="img" aria-label={summary} className="block select-none">
          {ticks.map((t) => (<g key={t}><line x1={sx(t)} x2={sx(t)} y1={top} y2={H - axis} stroke="var(--border)" strokeWidth={1} /><text x={sx(t)} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--muted)">{tick(t)}</text></g>))}
          {(lo < 0 || diverging) && <line x1={zero} x2={zero} y1={top} y2={H - axis} stroke="var(--muted)" strokeOpacity={0.5} strokeWidth={1} />}
          {data.map((r, i) => {
            const v = vals[i], y = top + i * rowH, by = y + (rowH - barH) / 2;
            const bx = v >= 0 ? zero : sx(v), bw = Math.max(2, Math.abs(sx(v) - zero));
            const active = tip?.i === i;
            const fill = diverging ? (v >= 0 ? "var(--viz-pos)" : "var(--viz-neg)") : "var(--accent)";
            const op = diverging || i === peak || active ? 1 : 0.5;
            const showVal = data.length <= 8 || i === peak || active;
            return (
              <g key={i}>
                {active && <rect x={0} y={y + 1} width={w} height={rowH - 2} rx={8} fill="var(--mint)" opacity={0.55} />}
                <text x={labelW} y={y + rowH / 2 + 4.5} textAnchor="end" fontSize={13} fontWeight={i === peak ? 600 : 400} fill="var(--fg)">{trunc(String(r[spec.label]))}</text>
                <path d={endRounded(bx, by, bw, barH, 4, v >= 0 ? "right" : "left")} fill={fill} opacity={op} className={v >= 0 ? "grow-xl" : "grow-xr"} style={{ animationDelay: `${i * 35}ms`, transition: "opacity .15s" }} />
                {showVal && <text x={v >= 0 ? sx(v) + 8 : sx(v) - 8} y={y + rowH / 2 + 4.5} textAnchor={v >= 0 ? "start" : "end"} fontSize={12} fontWeight={600} fill="var(--fg)" className="tabular-nums fade-in">{(diverging && v > 0 ? "+" : "") + compact(v)}</text>}
                <rect x={0} y={y} width={w} height={rowH} fill="transparent" onPointerEnter={at(i)} onPointerMove={at(i)} onPointerDown={at(i)} />
              </g>);
          })}
        </svg>
      </div>
      {tip && <Tip tip={tip} width={w} title={String(data[tip.i][spec.label])} lines={rowLines(data[tip.i], spec.measures)} />}
      {rows.length > 12 && <p className="px-4 pb-3 text-xs text-muted">Showing the first 12 of {rows.length} rows. Switch to Table for all of them.</p>}
    </div>
  );
}

/* ---------- vertical columns over ordered time ---------- */
function Columns({ rows, spec, measure }: { rows: Row[]; spec: Spec; measure: string }) {
  const [ref, w] = useWidth();
  const { tip, setTip, wrap, at } = useTip();
  const vals = rows.map((r) => num(r[measure]) || 0);
  const ticks = niceTicks(Math.min(0, ...vals), Math.max(0, ...vals), 4);
  const yMin = ticks[0], yMax = ticks[ticks.length - 1];
  const h = 232, ml = 46, mr = 8, mt = 22, mb = 28;
  const band = (w - ml - mr) / rows.length, bw = Math.min(40, Math.max(6, band * 0.62));
  const sy = (v: number) => mt + (1 - (v - yMin) / (yMax - yMin || 1)) * (h - mt - mb);
  const peak = vals.reduce((m, v, i) => (v > vals[m] ? i : m), 0);
  const maxLab = Math.max(...rows.map((r) => String(r[spec.label]).length));
  const step = Math.max(1, Math.ceil((maxLab * 6.6 + 10) / band));
  const summary = `Column chart of ${pretty(measure)} by ${pretty(spec.label)}, ${rows.length} points. Highest: ${rows[peak][spec.label]}, ${full(vals[peak])}.`;
  return (
    <div ref={wrap} className="relative" onPointerLeave={() => setTip(null)}>
      <div ref={ref}>
        <svg width={w} height={h} role="img" aria-label={summary} className="block select-none">
          {ticks.map((t) => (<g key={t}><line x1={ml} x2={w - mr} y1={sy(t)} y2={sy(t)} stroke="var(--border)" strokeWidth={1} opacity={t === 0 ? 1 : 0.7} /><text x={ml - 8} y={sy(t) + 4} textAnchor="end" fontSize={11} fill="var(--muted)" className="tabular-nums">{tick(t)}</text></g>))}
          {rows.map((r, i) => {
            const v = vals[i], cx = ml + band * (i + 0.5), active = tip?.i === i;
            const y0 = sy(0), y1 = sy(v), top = Math.min(y0, y1), hh = Math.max(2, Math.abs(y1 - y0));
            return (
              <g key={i}>
                {active && <rect x={cx - band / 2} y={mt - 6} width={band} height={h - mt - mb + 6} rx={6} fill="var(--mint)" opacity={0.55} />}
                <path d={endRounded(cx - bw / 2, top, bw, hh, 4, v >= 0 ? "top" : "bottom")} fill="var(--accent)" opacity={i === peak || active ? 1 : 0.5} className={v >= 0 ? "grow-yb" : "grow-yt"} style={{ animationDelay: `${i * 30}ms` }} />
                {i % step === 0 && <text x={cx} y={h - 8} textAnchor="middle" fontSize={11} fill="var(--muted)">{String(r[spec.label])}</text>}
                {i === peak && <text x={cx} y={top - 7} textAnchor="middle" fontSize={12} fontWeight={600} fill="var(--fg)" className="tabular-nums fade-in">{compact(v)}</text>}
                <rect x={cx - band / 2} y={0} width={band} height={h} fill="transparent" onPointerEnter={at(i)} onPointerMove={at(i)} onPointerDown={at(i)} />
              </g>);
          })}
        </svg>
      </div>
      {tip && <Tip tip={tip} width={w} title={String(rows[tip.i][spec.label])} lines={rowLines(rows[tip.i], spec.measures)} />}
    </div>
  );
}

/* ---------- lines: long series, and history + estimate ---------- */
export interface LinePoint { label: string; y: number; lo?: number; hi?: number; proj?: boolean; extra?: [string, string][] }

function Lines({ points, name }: { points: LinePoint[]; name: string }) {
  const [ref, w] = useWidth();
  const { tip, setTip, wrap, at } = useTip();
  const n = points.length;
  const h = 250, ml = 50, mr = 64, mt = 20, mb = 28;
  const all = points.flatMap((p) => [p.y, p.lo ?? p.y, p.hi ?? p.y]);
  const ticks = niceTicks(Math.min(...all), Math.max(...all), 4);
  const yMin = ticks[0], yMax = ticks[ticks.length - 1];
  const sx = (i: number) => ml + (n === 1 ? 0 : (i / (n - 1)) * (w - ml - mr));
  const sy = (v: number) => mt + (1 - (v - yMin) / (yMax - yMin || 1)) * (h - mt - mb);
  const firstProj = points.findIndex((p) => p.proj);
  const histEnd = firstProj === -1 ? n - 1 : firstProj - 1;
  const hist = points.slice(0, histEnd + 1).map((p, i) => `${i ? "L" : "M"}${sx(i)},${sy(p.y)}`).join("");
  const proj = firstProj === -1 ? "" : [histEnd, ...points.map((_, i) => i).slice(firstProj)].map((i, k) => `${k ? "L" : "M"}${sx(i)},${sy(points[i].y)}`).join("");
  const band = firstProj === -1 ? "" : (() => {
    const idx = [histEnd, ...points.map((_, i) => i).slice(firstProj)];
    const upper = idx.map((i, k) => `${k ? "L" : "M"}${sx(i)},${sy(points[i].proj ? points[i].hi ?? points[i].y : points[i].y)}`).join("");
    const lower = [...idx].reverse().map((i) => `L${sx(i)},${sy(points[i].proj ? points[i].lo ?? points[i].y : points[i].y)}`).join("");
    return upper + lower + "Z";
  })();
  const labelEvery = Math.max(1, Math.ceil(n / Math.max(2, Math.floor((w - ml - mr) / 74))));
  const hoverAt = (e: React.PointerEvent<SVGRectElement>) => {
    const b = wrap.current?.getBoundingClientRect(); if (!b) return;
    const i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - b.left - ml) / (w - ml - mr)) * (n - 1))));
    setTip({ x: e.clientX - b.left, y: e.clientY - b.top, i });
  };
  const hp = tip ? points[tip.i] : null;
  const end = points[n - 1];
  return (
    <div ref={wrap} className="relative" onPointerLeave={() => setTip(null)}>
      <div ref={ref}>
        <svg width={w} height={h} role="img" aria-label={`Line chart of ${name}, ${n} points from ${points[0].label} to ${end.label}.`} className="block select-none">
          {ticks.map((t) => (<g key={t}><line x1={ml} x2={w - mr} y1={sy(t)} y2={sy(t)} stroke="var(--border)" strokeWidth={1} opacity={0.7} /><text x={ml - 8} y={sy(t) + 4} textAnchor="end" fontSize={11} fill="var(--muted)" className="tabular-nums">{tick(t)}</text></g>))}
          {firstProj > 0 && <g className="fade-in"><line x1={(sx(histEnd) + sx(firstProj)) / 2} x2={(sx(histEnd) + sx(firstProj)) / 2} y1={mt - 4} y2={h - mb} stroke="var(--muted)" strokeOpacity={0.45} strokeDasharray="3 4" /><text x={(sx(histEnd) + sx(firstProj)) / 2 + 6} y={mt + 6} fontSize={11} fill="var(--muted)">Estimate</text></g>}
          {band && <path d={band} fill="var(--accent)" opacity={0.14} className="fade-in" />}
          <path d={hist} pathLength={1} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" className="draw" />
          {proj && <path d={proj} fill="none" stroke="var(--accent)" strokeWidth={2} strokeDasharray="6 5" strokeLinecap="round" className="fade-in" />}
          {points.map((p, i) => i % labelEvery === 0 && <text key={i} x={sx(i)} y={h - 8} textAnchor="middle" fontSize={11} fill="var(--muted)">{p.label}</text>)}
          {[histEnd, firstProj === -1 ? -1 : n - 1].filter((i) => i >= 0).map((i) => (
            <circle key={i} cx={sx(i)} cy={sy(points[i].y)} r={4.5} fill="var(--accent)" stroke="var(--card)" strokeWidth={2} />))}
          <text x={sx(n - 1) + 9} y={sy(end.y) + 4} fontSize={12} fontWeight={600} fill="var(--fg)" className="tabular-nums fade-in">{compact(end.y)}</text>
          {hp && tip && (<g><line x1={sx(tip.i)} x2={sx(tip.i)} y1={mt - 4} y2={h - mb} stroke="var(--muted)" strokeOpacity={0.5} /><circle cx={sx(tip.i)} cy={sy(hp.y)} r={5} fill="var(--accent)" stroke="var(--card)" strokeWidth={2} /></g>)}
          <rect x={ml - 10} y={0} width={w - ml - mr + 20} height={h} fill="transparent" onPointerEnter={hoverAt} onPointerMove={hoverAt} onPointerDown={hoverAt} />
        </svg>
      </div>
      {hp && tip && <Tip tip={tip} width={w} title={hp.label + (hp.proj ? " (estimate)" : "")} lines={hp.extra ?? [[name, full(hp.y)]]} />}
    </div>
  );
}

/* ---------- the card: title, Chart | Table toggle, measure picker ---------- */
export function ChartCard({ title, rows, table, note, foot }: { title?: string; rows: Row[]; table: ReactNode; note?: string; foot?: ReactNode }) {
  const spec = useMemo(() => chartSpec(rows), [rows]);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [measure, setMeasure] = useState<string | null>(null);
  if (!spec) return <>{table}</>;      // the table then carries the foot itself
  const m = measure && spec.measures.includes(measure) ? measure : spec.measure;
  const kind = kindOf(spec, rows.length, m);
  const seg = (v: "chart" | "table", Icon: typeof BarChart3, text: string) => (
    <button type="button" aria-pressed={view === v} onClick={() => setView(v)}
      className={`press inline-flex min-h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors ${view === v ? "bg-card text-fg shadow-sm" : "text-muted hover:text-fg"}`}><Icon className="size-3.5" aria-hidden />{text}</button>);
  return (
    <figure className="surface overflow-hidden rounded-2xl">
      <figcaption className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-border px-4 py-2.5">
        <span className="headline min-w-0 text-sm font-semibold">{title}</span>
        <span className="inline-flex shrink-0 rounded-full bg-mint/60 p-0.5" role="group" aria-label="View">{seg("chart", BarChart3, "Chart")}{seg("table", Table2, "Table")}</span>
      </figcaption>
      {view === "chart" ? (
        <div className="py-2">
          {(spec.measures.length > 1 || kind === "diverging") && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 pb-1 pt-1">
              {spec.measures.length > 1 && (
                <div className="flex flex-wrap gap-1.5" role="group" aria-label="Measure">
                  {spec.measures.map((x) => (<button key={x} type="button" aria-pressed={x === m} onClick={() => setMeasure(x)}
                    className={`press min-h-8 rounded-full border px-3 text-xs transition-colors ${x === m ? "border-accent bg-accent text-[color:var(--on-accent)]" : "border-border text-muted hover:bg-mint hover:text-fg"}`}>{pretty(x)}</button>))}
                </div>)}
              {kind === "diverging" && (
                <p className="flex items-center gap-3 text-xs text-muted"><span className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-sm" style={{ background: "var(--viz-neg)" }} />Decrease</span><span className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-sm" style={{ background: "var(--viz-pos)" }} />Increase</span></p>)}
            </div>)}
          <div className="px-1" key={m}>
            {kind === "columns" ? <Columns rows={rows} spec={spec} measure={m} />
              : kind === "line" ? <Lines name={pretty(m)} points={rows.map((r) => ({ label: String(r[spec.label]), y: num(r[m]) || 0, extra: rowLines(r, spec.measures) }))} />
              : <Bars rows={rows} spec={spec} measure={m} diverging={kind === "diverging"} />}
          </div>
        </div>
      ) : table}
      {note && <p className="border-t border-border px-4 py-2 text-xs text-muted">{note}</p>}
      {foot}
    </figure>
  );
}

/* ---------- history + estimate as one picture ---------- */
export function ForecastChart({ history, estimate, title }: { history: Row[]; estimate: Row[]; title: string }) {
  const points: LinePoint[] = useMemo(() => [
    ...history.map((r): LinePoint => ({ label: String(r.quarter), y: num(r.vehicles), extra: [["Reported", full(num(r.vehicles))]] })),
    ...estimate.map((r): LinePoint => ({ label: String(r.quarter), y: num(r.estimate), lo: num(r.low), hi: num(r.high), proj: true, extra: [["Estimate", full(num(r.estimate))], ["Low", full(num(r.low))], ["High", full(num(r.high))]] })),
  ], [history, estimate]);
  return (
    <figure className="surface overflow-hidden rounded-2xl">
      <figcaption className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-border px-4 py-2.5">
        <span className="headline text-sm font-semibold">{title}</span>
        <span className="flex items-center gap-4 text-xs text-muted">
          <span className="inline-flex items-center gap-1.5"><svg width="18" height="6" aria-hidden><line x1="0" x2="18" y1="3" y2="3" stroke="var(--accent)" strokeWidth="2" strokeLinecap="round" /></svg>Reported</span>
          <span className="inline-flex items-center gap-1.5"><svg width="18" height="6" aria-hidden><line x1="0" x2="18" y1="3" y2="3" stroke="var(--accent)" strokeWidth="2" strokeDasharray="4 3" /></svg>Estimate</span>
          <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-4 rounded-sm bg-accent/15" />Range</span>
        </span>
      </figcaption>
      <div className="px-1 py-2"><Lines name="Vehicles" points={points} /></div>
      <p className="border-t border-border px-4 py-2 text-xs text-muted">The estimate is a statistical projection from past quarters, not a company forecast. The shaded range comes from back-testing the same method on earlier quarters.</p>
    </figure>
  );
}
