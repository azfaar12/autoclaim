import { CATALOG, type CatalogEntry } from "./catalog";
import { CUSTOM_GROUPS } from "../aliases";

const API = "https://api.worldbank.org/v2";
export const START_YEAR = 1990;

async function getJson(url: string, tries = 3): Promise<any> {
  let last: unknown;
  for (let i = 0; i < tries; i++) {
    try {
      const res = await fetch(url, { headers: { accept: "application/json" }, signal: AbortSignal.timeout(60_000) });
      if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
      return await res.json();
    } catch (e) { last = e; await new Promise((r) => setTimeout(r, 800 * (i + 1))); }
  }
  throw last;
}

/** Follow pagination and return every row; throws if the page count does not match. */
async function allPages(url: string): Promise<any[]> {
  const first = await getJson(`${url}&page=1`);
  if (!Array.isArray(first) || first.length < 2) throw new Error(`Unexpected response shape (${url})`);
  const meta = first[0];
  if (meta.message || !first[1]) throw new Error(`World Bank error: ${JSON.stringify(meta.message ?? meta)}`);
  const rows: any[] = [...first[1]];
  for (let p = 2; p <= meta.pages; p++) {
    const page = await getJson(`${url}&page=${p}`);
    if (!page[1]) throw new Error(`Missing page ${p}/${meta.pages}`);
    rows.push(...page[1]);
  }
  if (rows.length !== Number(meta.total)) throw new Error(`Row count ${rows.length} != reported total ${meta.total}`);
  return rows;
}

export interface Meta {
  countries: { iso3: string; iso2: string; name: string; aliases: string[]; region: string; income_group: string }[];
  groups: { name: string; kind: "region" | "income" | "custom"; aliases: string[]; members: string[] }[];
  totalReported: number;
}

export async function fetchMetadata(): Promise<Meta> {
  const rows = await allPages(`${API}/country?format=json&per_page=500`);
  const real = rows.filter((c) => c.region?.value && c.region.id !== "NA" && c.region.value !== "Aggregates");
  const countries = real.map((c) => ({
    iso3: String(c.id), iso2: String(c.iso2Code), name: String(c.name), aliases: [] as string[],
    region: String(c.region.value), income_group: String(c.incomeLevel?.value ?? ""),
  }));
  if (countries.length < 150 || countries.some((c) => !/^[A-Z]{3}$/.test(c.iso3))) throw new Error(`Country metadata failed validation (${countries.length})`);
  const have = new Set(countries.map((c) => c.iso3));
  const groups: Meta["groups"] = [];
  const by = (key: "region" | "income_group", kind: "region" | "income") => {
    for (const v of new Set(countries.map((c) => c[key]).filter(Boolean)))
      if (v !== "Not classified") groups.push({ name: v, kind, aliases: [v.replace(/ & /g, " and ").replace(/\s*\(.*\)/, "")], members: countries.filter((c) => c[key] === v).map((c) => c.iso3) });
  };
  by("region", "region"); by("income_group", "income");
  for (const g of groups) { // plain-language aliases
    const l = g.name.toLowerCase();
    if (l.includes("lower middle")) g.aliases.push("lower middle income", "lower-middle-income");
    if (l.includes("upper middle")) g.aliases.push("upper middle income", "upper-middle-income");
    if (l === "low income") g.aliases.push("low-income countries", "poorest countries");
    if (l === "high income") g.aliases.push("high-income countries", "rich countries");
    if (l.startsWith("sub-saharan")) g.aliases.push("africa", "sub saharan africa", "africa south of the sahara");
    if (l.startsWith("middle east")) g.aliases.push("mena", "middle east", "north africa");
    if (l.startsWith("latin")) g.aliases.push("latin america", "south america");
    if (l.startsWith("east asia")) g.aliases.push("east asia", "asia pacific");
    if (l.startsWith("europe")) g.aliases.push("europe", "central asia");
  }
  for (const c of CUSTOM_GROUPS) groups.splice(0, groups.length, ...groups.filter((g) => g.name !== c.name));
  for (const c of CUSTOM_GROUPS) groups.push({ name: c.name, kind: "custom", aliases: c.aliases, members: c.members.filter((m) => have.has(m)) });
  return { countries, groups, totalReported: rows.length };
}

export interface IndicatorData { entry: CatalogEntry; rows: { iso3: string; year: number; value: number | null }[]; coverage_start: number | null; coverage_end: number | null }

/** Fetch and validate the whole indicator before anything is written. */
export async function fetchIndicator(entry: CatalogEntry, valid: Set<string>, endYear = new Date().getFullYear()): Promise<IndicatorData> {
  const raw = await allPages(`${API}/country/all/indicator/${entry.code}?format=json&per_page=20000&date=${START_YEAR}:${endYear}`);
  const rows: IndicatorData["rows"] = [];
  const seen = new Set<string>();
  for (const r of raw) {
    if (r.indicator?.id !== entry.code) throw new Error(`${entry.code}: response contains indicator ${r.indicator?.id}`);
    const iso3 = r.countryiso3code as string;
    if (!iso3 || !valid.has(iso3)) continue; // aggregates are excluded
    const year = Number(r.date);
    if (!Number.isInteger(year) || year < START_YEAR || year > endYear) throw new Error(`${entry.code}: year out of range (${r.date})`);
    if (r.value !== null && typeof r.value !== "number") throw new Error(`${entry.code}: non-numeric value for ${iso3} ${year}`);
    const k = `${iso3}:${year}`; if (seen.has(k)) throw new Error(`${entry.code}: duplicate row ${k}`); seen.add(k);
    rows.push({ iso3, year, value: r.value });
  }
  const years = rows.filter((r) => r.value !== null).map((r) => r.year);
  if (rows.length < 1000 || !years.length) throw new Error(`${entry.code}: only ${rows.length} rows, refusing to import`);
  return { entry, rows, coverage_start: Math.min(...years), coverage_end: Math.max(...years) };
}

export { CATALOG };
