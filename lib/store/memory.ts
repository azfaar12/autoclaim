import type { Country, CountryGroup, Indicator, IndicatorHit, ObsRow } from "../types";
import type { DataStore } from "./types";

/** In-memory store used by unit tests and the agent smoke test. */
export class MemoryStore implements DataStore {
  constructor(
    public countries: Country[], public groups: CountryGroup[], public indicators: Indicator[], public obs: (ObsRow & { code: string })[],
  ) {}
  async listCountries() { return this.countries; }
  async listGroups() { return this.groups; }
  async getIndicator(code: string) { return this.indicators.find((i) => i.code === code) ?? null; }
  async searchIndicators(query: string, limit: number): Promise<IndicatorHit[]> {
    const q = query.toLowerCase();
    const words = q.split(/[^a-z0-9]+/).filter((w) => w.length > 2);
    const hits: IndicatorHit[] = [];
    for (const i of this.indicators) {
      const syn = i.synonyms.some((s) => q.includes(s.toLowerCase()));
      const label = words.filter((w) => `${i.label} ${i.short_label}`.toLowerCase().includes(w)).length;
      const desc = words.filter((w) => i.description.toLowerCase().includes(w)).length;
      const rank = (syn ? 1 : 0) + label * 0.3 + desc * 0.05;
      if (rank > 0) hits.push({ code: i.code, label: i.label, unit: i.unit, coverage_start: i.coverage_start, coverage_end: i.coverage_end, rank, matched: syn ? "synonym" : label ? "label" : "description" });
    }
    return hits.sort((a, b) => b.rank - a.rank).slice(0, limit);
  }
  async getObservations(code: string, iso3: string[], start: number, end: number) {
    return this.obs.filter((o) => o.code === code && iso3.includes(o.iso3) && o.year >= start && o.year <= end);
  }
}
