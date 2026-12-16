import { describe, expect, it } from "vitest";
import { analyze, analyzeSchema } from "../lib/tools/analyze";
import { getIndicatorData } from "../lib/tools/data";
import { runTool } from "../lib/tools";
import { resolveCountries } from "../lib/tools/resolve";
import { searchIndicators } from "../lib/tools/search";
import { makeCtx } from "./fixture";

const GDP = "NY.GDP.MKTP.KD.ZG";
const load = (ctx = makeCtx(), countries = ["PAK", "IND", "BGD", "NPL"], s = 2018, e = 2024, code = GDP) => getIndicatorData(ctx, { indicator: code, countries, start_year: s, end_year: e }).then((r) => ({ ctx, r }));
const an = (ctx: any, ref: string, o: any) => analyze(ctx, analyzeSchema.parse({ dataset_ref: ref, ...o })) as Promise<any>;

describe("resolve_countries", () => {
  it("accepts names, codes, aliases", async () => {
    const r: any = await resolveCountries(makeCtx(), { names: ["Pakistan", "ind", "Pak", "the United States", "UK"] });
    expect(r.iso3.sort()).toEqual(["GBR", "IND", "PAK", "USA"]);
  });
  it("expands groups", async () => {
    const r: any = await resolveCountries(makeCtx(), { names: ["South Asia"] });
    expect(r.iso3).toHaveLength(8);
    expect(r.groups[0].n).toBe(8);
  });
  it("suggests for unknown", async () => {
    const r: any = await resolveCountries(makeCtx(), { names: ["Atlantis", "Pakistn"] });
    expect(r.unresolved.map((u: any) => u.input)).toContain("Atlantis");
    expect(r.unresolved.find((u: any) => u.input === "Pakistn").suggestions).toContain("Pakistan");
  });
  it("errors above 12 countries", async () => {
    const r: any = await resolveCountries(makeCtx(), { names: ["G20"] });
    expect(r.iso3.length).toBeGreaterThan(0);
    const big: any = await resolveCountries(makeCtx(), { names: ["South Asia", "CAN", "FRA", "DEU", "ITA", "JPN"] });
    expect(big.error).toBe("too_many_countries");
  });
});

describe("search_indicators", () => {
  it("maps cost of living to inflation", async () => {
    const r: any = await searchIndicators(makeCtx(), { query: "cost of living", limit: 3 });
    expect(r.indicators[0].code).toBe("FP.CPI.TOTL.ZG");
  });
  it("empty for unsupported", async () => {
    const r: any = await searchIndicators(makeCtx(), { query: "bitcoin", limit: 3 });
    expect(r.indicators).toEqual([]);
    expect(r.guidance).toBeTruthy();
  });
});

describe("get_indicator_data", () => {
  it("returns a run-scoped ref, ids and missing years; builds the block", async () => {
    const { ctx, r } = await load();
    expect(r.dataset_ref).toBe("ds_1");
    const block = ctx.currentBlock()!;
    expect(block.kind).toBe("line");
    expect(block.missing.BGD).toEqual([2024]);
    expect(block.rows.find((x) => x.iso3 === "BGD" && x.year === 2024)!.value).toBeNull();
    expect(Object.keys(ctx.values).length).toBe(27);
  });
  it("bar for a single year, stat for one value", async () => {
    expect((await load(makeCtx(), ["PAK", "IND"], 2022, 2022)).ctx.currentBlock()!.kind).toBe("bar");
    expect((await load(makeCtx(), ["PAK"], 2022, 2022)).ctx.currentBlock()!.kind).toBe("stat");
  });
  it("rejects bad input", async () => {
    await expect(load(makeCtx(), ["PAK"], 1980, 2024)).rejects.toThrow(/35/);
    await expect(load(makeCtx(), ["XXX"])).rejects.toThrow(/Unknown country/);
    await expect(load(makeCtx(), ["PAK"], 2018, 2024, "NOPE")).rejects.toThrow(/not in the database/);
    await expect(load(makeCtx(), ["PAK"], 2030, 2031)).rejects.toThrow(/No data after 2024/);
  });
  it("clamps a future end year", async () => {
    const { r } = await load(makeCtx(), ["PAK"], 2020, 2030);
    expect(r.filters.end_year).toBe(2024);
    expect(r.notes[0]).toMatch(/clamped/);
  });
  it("validates args with zod before running", async () => {
    const ctx = makeCtx();
    const out = await runTool(ctx, "get_indicator_data", { indicator: GDP, countries: Array(13).fill("PAK"), start_year: 2018, end_year: 2020 });
    expect(out.ok).toBe(false);
    expect(ctx.trace[0].status).toBe("error");
  });
});

describe("analyze", () => {
  it("change from 2020", async () => {
    const { ctx, r } = await load();
    const a = await an(ctx, r.dataset_ref, { operation: "change", from_year: 2020, to_year: 2022 });
    const pak = a.rows.find((x: any) => x.iso3 === "PAK");
    expect(pak.change.value).toBeCloseTo(7.5);
    expect(ctx.values[pak.change.id].display).toBe("+7.5 pp");
    expect(ctx.currentBlock()!.analyses).toHaveLength(1);
  });
  it("peak reports ties", async () => {
    const ctx = makeCtx();
    ctx.store.getObservations = async () => [{ iso3: "PAK", year: 2019, value: 5 }, { iso3: "PAK", year: 2021, value: 5 }, { iso3: "PAK", year: 2020, value: 1 }];
    const { r } = await load(ctx, ["PAK"], 2019, 2021);
    const a = await an(ctx, r.dataset_ref, { operation: "peak" });
    expect(a.rows[0].years).toEqual([2019, 2021]);
  });
  it("average uses only shared years, then rank", async () => {
    const { ctx, r } = await load();
    const a = await an(ctx, r.dataset_ref, { operation: "average" });
    expect(a.years_used).toEqual([2018, 2019, 2020, 2021, 2022, 2023]); // BGD lacks 2024
    const rk = await an(ctx, r.dataset_ref, { operation: "rank", basis: "average" });
    expect(rk.rows[0].iso3).toBe("BGD");
    expect(rk.rows[0].rank).toBe(1);
  });
  it("rank for a year", async () => {
    const { ctx, r } = await load();
    const rk = await an(ctx, r.dataset_ref, { operation: "rank", year: 2024 });
    expect(rk.rows.map((x: any) => x.iso3)).toEqual(["IND", "NPL", "PAK"]);
    expect(rk.unavailable[0]).toMatch(/Bangladesh/);
  });
  it("change defaults to min -> latest", async () => {
    const { ctx, r } = await load();
    const a = await an(ctx, r.dataset_ref, { operation: "change" });
    const ind = a.rows.find((x: any) => x.iso3 === "IND");
    expect(ind.from.year).toBe(2020);
    expect(ind.to.year).toBe(2024);
  });
  it("cagr on levels and gap in pp", async () => {
    const ctx = makeCtx();
    const { r } = await load(ctx, ["PAK", "IND"], 2018, 2024, "SP.POP.TOTL");
    const c = await an(ctx, r.dataset_ref, { operation: "cagr" });
    expect(c.rows[0].cagr_pct.value).toBeCloseTo(2, 1);
    const ctx2 = makeCtx();
    const g = await load(ctx2);
    const gap = await an(ctx2, g.r.dataset_ref, { operation: "gap", country_a: "IND", country_b: "PAK", from_year: 2021, to_year: 2022 });
    expect(gap.rows[0].gap.value).toBeCloseTo(3.2);
    expect(ctx2.values[gap.rows[0].gap.id].display).toBe("+3.2 pp");
  });
  it("reports no shared years", async () => {
    const ctx = makeCtx();
    ctx.store.getObservations = async () => [{ iso3: "PAK", year: 2019, value: 5 }, { iso3: "IND", year: 2020, value: 4 }];
    const { r } = await load(ctx, ["PAK", "IND"], 2019, 2020);
    await expect(an(ctx, r.dataset_ref, { operation: "average" })).rejects.toThrow(/not comparable/);
  });
  it("dataset refs do not cross runs", async () => {
    const { r } = await load();
    const other = makeCtx();
    await expect(an(other, r.dataset_ref, { operation: "peak" })).rejects.toThrow(/Unknown dataset_ref/);
  });
});
