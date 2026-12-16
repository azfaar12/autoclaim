import type { SupabaseClient } from "@supabase/supabase-js";
import type { Country, CountryGroup, Indicator, IndicatorHit, ObsRow } from "../types";
import { DataError, type DataStore } from "./types";

/** Reads public data through the caller's session (RLS select policy). */
export class SupabaseStore implements DataStore {
  constructor(private db: SupabaseClient) {}
  private static cache: { at: number; countries: Country[]; groups: CountryGroup[] } | null = null;

  private async meta() {
    const c = SupabaseStore.cache;
    if (c && Date.now() - c.at < 10 * 60_000) return c;
    const [cs, gs, ms] = await Promise.all([
      this.db.from("countries").select("iso3,iso2,name,aliases,region,income_group").limit(1000),
      this.db.from("country_groups").select("id,name,kind,aliases"),
      this.db.from("country_group_members").select("group_id,iso3").limit(5000),
    ]);
    if (cs.error || gs.error || ms.error) throw new DataError("Could not read country data");
    if (!cs.data?.length) throw new DataError("No countries imported yet. Run npm run import.");
    const members = new Map<number, string[]>();
    for (const m of ms.data ?? []) (members.get(m.group_id) ?? members.set(m.group_id, []).get(m.group_id)!).push(m.iso3);
    const groups: CountryGroup[] = (gs.data ?? []).map((g) => ({ name: g.name, kind: g.kind, aliases: g.aliases ?? [], members: members.get(g.id) ?? [] }));
    SupabaseStore.cache = { at: Date.now(), countries: cs.data as Country[], groups };
    return SupabaseStore.cache;
  }
  async listCountries() { return (await this.meta()).countries; }
  async listGroups() { return (await this.meta()).groups; }
  async getIndicator(code: string) {
    const { data, error } = await this.db.from("indicators").select("code,label,short_label,unit,unit_type,description,synonyms,source_url,coverage_start,coverage_end").eq("code", code).maybeSingle();
    if (error) throw new DataError("Could not read indicators");
    return (data as Indicator) ?? null;
  }
  async searchIndicators(query: string, limit: number): Promise<IndicatorHit[]> {
    const { data, error } = await this.db.rpc("search_indicators_rpc", { q: query, lim: limit });
    if (error) throw new DataError("Indicator search failed");
    return (data ?? []).map((r: any) => ({ code: r.code, label: r.label, unit: r.unit, coverage_start: r.coverage_start, coverage_end: r.coverage_end, matched: r.matched, rank: r.rank }));
  }
  async getObservations(code: string, iso3: string[], start: number, end: number): Promise<ObsRow[]> {
    const { data, error } = await this.db.from("observations").select("iso3,year,value")
      .eq("indicator_code", code).in("iso3", iso3).gte("year", start).lte("year", end).limit(1000);
    if (error) throw new DataError("Could not read observations");
    return (data ?? []).map((r) => ({ iso3: r.iso3, year: r.year, value: r.value === null ? null : Number(r.value) }));
  }
}
