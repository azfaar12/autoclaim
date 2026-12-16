import { MemoryStore } from "../lib/store/memory";
import { CATALOG } from "../lib/import/catalog";
import { RunContext } from "../lib/tools/context";

const C = (iso3: string, name: string, region = "South Asia") => ({ iso3, iso2: iso3.slice(0, 2), name, aliases: [], region, income_group: "Lower middle income" });
const countries = [C("PAK", "Pakistan"), C("IND", "India"), C("BGD", "Bangladesh"), C("NPL", "Nepal"), C("USA", "United States", "North America"), C("GBR", "United Kingdom", "Europe"),
  ...["AFG", "BTN", "LKA", "MDV", "CAN", "FRA", "DEU", "ITA", "JPN"].map((i) => C(i, i))];
const groups = [{ name: "South Asia", kind: "region" as const, aliases: [], members: ["AFG", "BGD", "BTN", "IND", "LKA", "MDV", "NPL", "PAK"] }];
const ind = (code: string) => ({ ...CATALOG.find((c) => c.code === code)!, source_url: `https://data.worldbank.org/indicator/${code}`, coverage_start: 2015, coverage_end: 2024 });
const gdp: Record<string, (number | null)[]> = { // 2018..2024
  PAK: [6.1, 3.1, -1.3, 6.5, 6.2, -0.2, 2.5], IND: [6.5, 3.9, -5.8, 9.7, 7.6, 9.2, 6.5], BGD: [7.9, 8.2, 3.4, 6.9, 7.1, 5.8, null], NPL: [6.7, 6.7, -2.4, 4.8, 5.6, 3.7, 3.9],
};
const obs: any[] = [];
for (const [iso, vals] of Object.entries(gdp)) vals.forEach((v, k) => obs.push({ code: "NY.GDP.MKTP.KD.ZG", iso3: iso, year: 2018 + k, value: v }));
for (const [iso, v0] of [["PAK", 200], ["IND", 100]] as const) for (let y = 2018; y <= 2024; y++) obs.push({ code: "SP.POP.TOTL", iso3: iso, year: y, value: v0 * 1e6 * Math.pow(1.02, y - 2018) });

export const makeStore = () => new MemoryStore(countries, groups, [ind("NY.GDP.MKTP.KD.ZG"), ind("FP.CPI.TOTL.ZG"), ind("SP.POP.TOTL")], obs);
export const makeCtx = () => new RunContext(makeStore());
