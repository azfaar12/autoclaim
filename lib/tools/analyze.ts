import { z } from "zod";
import { formatDelta, formatPct, formatValue } from "../format";
import type { AnalysisTable } from "../types";
import { RunContext, ToolError, type Dataset } from "./context";

export const analyzeSchema = z.object({
  dataset_ref: z.string().min(3).max(20),
  operation: z.enum(["peak", "trough", "average", "change", "cagr", "gap", "rank"]),
  from_year: z.number().int().optional(),
  to_year: z.number().int().optional(),
  year: z.number().int().optional(),
  basis: z.enum(["year", "average"]).optional(),
  order: z.enum(["desc", "asc"]).optional(),
  country_a: z.string().regex(/^[A-Za-z]{3}$/).optional(),
  country_b: z.string().regex(/^[A-Za-z]{3}$/).optional(),
});
type In = z.infer<typeof analyzeSchema>;
type Cell = { text: string; id?: string };
const r3 = (n: number) => Math.round(n * 1000) / 1000;

function sharedYears(ds: Dataset, isos: string[], from: number, to: number) {
  const ys: number[] = [];
  for (let y = from; y <= to; y++) if (isos.every((i) => ds.series.get(i)?.get(y)?.v != null)) ys.push(y);
  return ys;
}

export async function analyze(ctx: RunContext, input: In) {
  const ds = ctx.datasets.get(input.dataset_ref);
  if (!ds) throw new ToolError("validation", `Unknown dataset_ref ${input.dataset_ref}. Call get_indicator_data first in this run.`);
  const isos = ds.countries.map((c) => c.iso3);
  const name = (i: string) => ds.countries.find((c) => c.iso3 === i)?.name ?? i;
  const from = input.from_year ?? ds.start, to = input.to_year ?? ds.end;
  const fmt = (v: number) => formatValue(v, ds.unit_type, ds.unit);
  const val = (v: number, label: string, iso?: string, year?: number, display?: string) =>
    ctx.addValue({ value: v, display: display ?? fmt(v), unit: ds.unit, label, iso3: iso, year, tool: "analyze" });
  const table: AnalysisTable = { title: "", columns: [], rows: [] };
  const rows: unknown[] = [];
  const unavailable: string[] = [];
  let yearsUsed: number[] | string = [];
  const op = input.operation;
  const obs = (i: string, y: number) => ds.series.get(i)?.get(y);

  if (op === "peak" || op === "trough") {
    table.title = `${op === "peak" ? "Peak" : "Trough"} — ${ds.label}`; table.columns = ["Country", op === "peak" ? "Highest" : "Lowest", "Year(s)"];
    for (const i of isos) {
      const pts = [...(ds.series.get(i) ?? [])].filter(([y, o]) => o.v != null && y >= from && y <= to);
      if (!pts.length) { unavailable.push(`${name(i)}: no data in ${from}-${to}`); continue; }
      const best = pts.reduce((a, [, o]) => (op === "peak" ? Math.max(a, o.v!) : Math.min(a, o.v!)), op === "peak" ? -Infinity : Infinity);
      const years = pts.filter(([, o]) => Math.abs(o.v! - best) < 1e-9).map(([y]) => y).sort();
      const id = val(best, `${name(i)} ${op}: ${ds.label}`, i, years[0]);
      rows.push({ iso3: i, value: r3(best), id, years });
      table.rows.push({ key: i, cells: [{ text: name(i) }, { text: fmt(best), id }, { text: years.join(", ") }] });
    }
    yearsUsed = `${from}-${to}`;
  } else if (op === "average" || op === "rank") {
    const useAvg = op === "average" || input.basis === "average" || (op === "rank" && input.year == null && input.basis !== "year");
    const order = input.order ?? "desc";
    if (useAvg) {
      const ys = sharedYears(ds, isos, from, to);
      if (!ys.length) {
        throw new ToolError("unavailable", `No years in ${from}-${to} where every country has data, so averages are not comparable.`,
          { coverage_by_country: Object.fromEntries(isos.map((i) => [name(i), [...(ds.series.get(i) ?? [])].filter(([, o]) => o.v != null).map(([y]) => y).length])) });
      }
      yearsUsed = ys;
      const list = isos.map((i) => ({ i, a: ys.reduce((s, y) => s + obs(i, y)!.v!, 0) / ys.length })).sort((a, b) => (order === "desc" ? b.a - a.a : a.a - b.a));
      table.title = `${op === "rank" ? "Ranking by" : "Average"} ${ds.label}, ${ys[0]}-${ys.at(-1)} (${ys.length} shared years)`;
      table.columns = op === "rank" ? ["Rank", "Country", "Average"] : ["Country", "Average"];
      let rank = 0, prev: number | null = null;
      list.forEach(({ i, a }, k) => {
        if (prev === null || Math.abs(a - prev) > 1e-9) rank = k + 1; prev = a;
        const id = val(a, `${name(i)} average ${ys[0]}-${ys.at(-1)}: ${ds.label}`, i);
        rows.push({ rank, iso3: i, name: name(i), average: r3(a), id });
        const cells: Cell[] = [{ text: name(i) }, { text: fmt(a), id }];
        table.rows.push({ key: i, cells: op === "rank" ? [{ text: String(rank) }, ...cells] : cells });
      });
    } else {
      const y = input.year ?? ds.end;
      const have = isos.filter((i) => obs(i, y)?.v != null);
      isos.filter((i) => !have.includes(i)).forEach((i) => unavailable.push(`${name(i)}: no ${y} value`));
      if (!have.length) throw new ToolError("unavailable", `No country has a value for ${y}.`);
      yearsUsed = [y];
      const list = have.map((i) => ({ i, v: obs(i, y)!.v!, id: obs(i, y)!.id! })).sort((a, b) => (order === "desc" ? b.v - a.v : a.v - b.v));
      table.title = `Ranking by ${ds.label}, ${y}`; table.columns = ["Rank", "Country", String(y)];
      let rank = 0, prev: number | null = null;
      list.forEach(({ i, v, id }, k) => {
        if (prev === null || Math.abs(v - prev) > 1e-9) rank = k + 1; prev = v;
        rows.push({ rank, iso3: i, name: name(i), value: r3(v), id });
        table.rows.push({ key: i, cells: [{ text: String(rank) }, { text: name(i) }, { text: fmt(v), id }] });
      });
    }
  } else if (op === "change" || op === "cagr") {
    table.title = `${op === "change" ? "Change" : "Compound annual growth"} — ${ds.label}`;
    table.columns = op === "change" ? ["Country", "From", "To", "Change", "% change"] : ["Country", "From", "To", "CAGR"];
    const items: { i: string; sort: number; cells: Cell[]; row: unknown }[] = [];
    for (const i of isos) {
      const pts = [...(ds.series.get(i) ?? [])].filter(([, o]) => o.v != null).sort((a, b) => a[0] - b[0]);
      if (!pts.length) { unavailable.push(`${name(i)}: no data`); continue; }
      let a: [number, { v: number | null; id: string | null }] | undefined;
      let b: [number, { v: number | null; id: string | null }] | undefined;
      if (input.from_year != null) a = pts.find(([y]) => y === input.from_year);
      else if (op === "change" && input.to_year == null) a = pts.reduce((m, p) => (p[1].v! < m[1].v! ? p : m)); // min to latest
      else a = pts.find(([y]) => y >= from);
      if (input.to_year != null) b = pts.find(([y]) => y === input.to_year);
      else b = pts.at(-1);
      if (!a || !b) { unavailable.push(`${name(i)}: no value for ${!a ? (input.from_year ?? "start") : input.to_year}`); continue; }
      if (b[0] <= a[0]) { unavailable.push(`${name(i)}: to-year must follow from-year`); continue; }
      const av = a[1].v!, bv = b[1].v!;
      const ca: Cell = { text: `${fmt(av)} (${a[0]})`, id: a[1].id! }, cb: Cell = { text: `${fmt(bv)} (${b[0]})`, id: b[1].id! };
      if (op === "change") {
        const abs = bv - av, pct = av !== 0 ? (abs / Math.abs(av)) * 100 : null;
        const idAbs = val(abs, `${name(i)} change ${a[0]}-${b[0]}: ${ds.label}`, i, b[0], formatDelta(abs, ds.unit_type, ds.unit));
        const idPct = pct != null ? val(pct, `${name(i)} % change ${a[0]}-${b[0]}`, i, b[0], formatPct(pct)) : null;
        items.push({ i, sort: abs, cells: [{ text: name(i) }, ca, cb, { text: formatDelta(abs, ds.unit_type, ds.unit), id: idAbs }, { text: pct != null ? formatPct(pct) : "—", id: idPct ?? undefined }],
          row: { iso3: i, name: name(i), from: { year: a[0], value: r3(av), id: a[1].id }, to: { year: b[0], value: r3(bv), id: b[1].id }, change: { value: r3(abs), id: idAbs }, pct_change: idPct ? { value: r3(pct!), id: idPct } : null } });
      } else {
        const n = b[0] - a[0];
        if (av <= 0 || bv <= 0) { unavailable.push(`${name(i)}: CAGR needs positive start and end values`); continue; }
        const g = (Math.pow(bv / av, 1 / n) - 1) * 100;
        const id = val(g, `${name(i)} CAGR ${a[0]}-${b[0]}`, i, b[0], `${g.toFixed(1)}% a year`);
        items.push({ i, sort: g, cells: [{ text: name(i) }, ca, cb, { text: `${g.toFixed(1)}%`, id }], row: { iso3: i, name: name(i), from_year: a[0], to_year: b[0], cagr_pct: { value: r3(g), id } } });
      }
    }
    items.sort((x, y) => y.sort - x.sort).forEach((it) => { rows.push(it.row); table.rows.push({ key: it.i, cells: it.cells }); });
    yearsUsed = `${from}-${to}`;
  } else if (op === "gap") {
    const a = input.country_a?.toUpperCase(), b = input.country_b?.toUpperCase();
    if (!a || !b || !isos.includes(a) || !isos.includes(b)) throw new ToolError("validation", "gap needs country_a and country_b, both present in the dataset.");
    const ys: number[] = [];
    for (let y = from; y <= to; y++) if (obs(a, y)?.v != null && obs(b, y)?.v != null) ys.push(y);
    if (!ys.length) throw new ToolError("unavailable", `${name(a)} and ${name(b)} share no years with data in ${from}-${to}.`);
    yearsUsed = ys;
    table.title = `Gap: ${name(a)} minus ${name(b)} — ${ds.label}`; table.columns = ["Year", name(a), name(b), "Gap"];
    let sum = 0;
    for (const y of ys) {
      const d = obs(a, y)!.v! - obs(b, y)!.v!; sum += d;
      const id = val(d, `${name(a)} − ${name(b)} ${y}`, undefined, y, formatDelta(d, ds.unit_type, ds.unit));
      rows.push({ year: y, a: { value: r3(obs(a, y)!.v!), id: obs(a, y)!.id }, b: { value: r3(obs(b, y)!.v!), id: obs(b, y)!.id }, gap: { value: r3(d), id } });
      table.rows.push({ key: String(y), cells: [{ text: String(y) }, { text: fmt(obs(a, y)!.v!), id: obs(a, y)!.id! }, { text: fmt(obs(b, y)!.v!), id: obs(b, y)!.id! }, { text: formatDelta(d, ds.unit_type, ds.unit), id }] });
    }
    const avg = sum / ys.length;
    const idAvg = val(avg, `Average gap ${name(a)} − ${name(b)}`, undefined, undefined, formatDelta(avg, ds.unit_type, ds.unit));
    rows.push({ average_gap: { value: r3(avg), id: idAvg } });
    table.rows.push({ key: "avg", cells: [{ text: "Average" }, { text: "" }, { text: "" }, { text: formatDelta(avg, ds.unit_type, ds.unit), id: idAvg }] });
  }
  if (!rows.length) throw new ToolError("unavailable", "Comparison unavailable: " + (unavailable.join("; ") || "no usable data"));
  if (unavailable.length) table.note = unavailable.join("; ");
  const list = ctx.analyses.get(ds.ref) ?? [];
  list.push(table); ctx.analyses.set(ds.ref, list);
  return { operation: op, years_used: yearsUsed, countries_used: rows.length, rows, unavailable, unit: ds.unit, series_type: ds.unit_type === "percent" || ds.unit_type === "rate" ? "rate (differences are percentage points)" : "level" };
}
