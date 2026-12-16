import { z } from "zod";
import { formatValue } from "../format";
import type { DataBlock, DataRow } from "../types";
import { RunContext, ToolError, type Dataset } from "./context";

export const MAX_SPAN = 35;
export const dataSchema = z.object({
  indicator: z.string().min(3).max(40),
  countries: z.array(z.string().regex(/^[A-Za-z]{3}$/, "ISO3 code expected").transform((s) => s.toUpperCase())).min(1).max(12),
  start_year: z.number().int().min(1960).max(2100),
  end_year: z.number().int().min(1960).max(2100),
});

export async function getIndicatorData(ctx: RunContext, input: z.infer<typeof dataSchema>) {
  const { indicator: code, start_year } = input;
  let end = input.end_year;
  if (end < start_year) throw new ToolError("validation", "end_year must be >= start_year");
  if (end - start_year + 1 > MAX_SPAN) throw new ToolError("validation", `Year span is limited to ${MAX_SPAN} years.`);
  const ind = await ctx.store.getIndicator(code);
  if (!ind) throw new ToolError("validation", `Indicator ${code} is not in the database. Use search_indicators.`);
  const countries = await ctx.store.listCountries();
  const byIso = new Map(countries.map((c) => [c.iso3, c]));
  const unknown = [...new Set(input.countries)].filter((c) => !byIso.has(c));
  if (unknown.length) throw new ToolError("validation", `Unknown country codes: ${unknown.join(", ")}. Use resolve_countries.`);
  const isos = [...new Set(input.countries)];
  const lastYear = ind.coverage_end ?? new Date().getFullYear() - 1;
  const notes: string[] = [];
  if (start_year > lastYear) throw new ToolError("validation", `No data after ${lastYear}. ${ind.label} covers ${ind.coverage_start ?? "?"}-${lastYear}. Forecasts are out of scope.`, { latest_year: lastYear });
  if (end > lastYear) { notes.push(`end_year ${end} is beyond the data; clamped to ${lastYear}.`); end = lastYear; }

  const rows = await ctx.store.getObservations(code, isos, start_year, end);
  const series = new Map<string, Map<number, { v: number | null; id: string | null }>>();
  isos.forEach((i) => series.set(i, new Map()));
  for (const r of rows) {
    if (r.value === null) continue;
    const id = ctx.addValue({ value: r.value, display: formatValue(r.value, ind.unit_type, ind.unit), unit: ind.unit, label: `${byIso.get(r.iso3)!.name} ${r.year}: ${ind.short_label}`, iso3: r.iso3, year: r.year, tool: "get_indicator_data" });
    series.get(r.iso3)!.set(r.year, { v: r.value, id });
  }
  if (![...series.values()].some((m) => m.size)) {
    throw new ToolError("no_data", `No ${ind.label} observations for these countries in ${start_year}-${end}.`, { coverage: `${ind.coverage_start}-${lastYear}` });
  }
  const dataRows: DataRow[] = [];
  const missing: Record<string, number[]> = {};
  const model: Record<string, unknown> = {};
  const small = isos.length * (end - start_year + 1) <= 12;
  for (const iso of isos) {
    const m = series.get(iso)!;
    missing[iso] = [];
    for (let y = start_year; y <= end; y++) {
      const o = m.get(y);
      if (!o) missing[iso].push(y);
      dataRows.push({ iso3: iso, name: byIso.get(iso)!.name, year: y, value: o?.v ?? null, id: o?.id ?? null });
    }
    const pts = [...m.entries()].sort((a, b) => a[0] - b[0]);
    const vals = pts.map(([y, o]) => [y, Math.round(o.v! * 1000) / 1000, o.id] as const);
    model[iso] = small ? { name: byIso.get(iso)!.name, points: vals, missing_years: missing[iso].length ? missing[iso] : undefined }
      : { name: byIso.get(iso)!.name, n: vals.length, first: vals[0] ?? null, last: vals.at(-1) ?? null,
          min: vals.length ? vals.reduce((a, b) => (b[1] < a[1] ? b : a)) : null, max: vals.length ? vals.reduce((a, b) => (b[1] > a[1] ? b : a)) : null,
          missing_years: missing[iso].length ? missing[iso] : undefined };
  }
  const ref = ctx.newRef();
  const kind: DataBlock["kind"] = start_year === end && isos.length === 1 ? "stat" : start_year === end ? "bar" : "line";
  const block: DataBlock = {
    kind, indicator: { code, label: ind.label, unit: ind.unit, unit_type: ind.unit_type, source_url: ind.source_url },
    countries: isos.map((i) => ({ iso3: i, name: byIso.get(i)!.name })), years: [start_year, end], rows: dataRows, missing, call: ctx.call, analyses: [],
  };
  const ds: Dataset = { ref, code, label: ind.label, unit: ind.unit, unit_type: ind.unit_type, source_url: ind.source_url, start: start_year, end, call: ctx.call, countries: block.countries, series, block };
  ctx.datasets.set(ref, ds);
  ctx.lastRef = ref;
  return {
    dataset_ref: ref, indicator: { code, label: ind.label, unit: ind.unit }, filters: { countries: isos, start_year, end_year: end },
    source: ind.source_url, notes,
    shape: small ? "points are [year, value, value_id]" : "summary [year, value, value_id]; the app draws every point; use analyze to compute",
    series: model,
  };
}
