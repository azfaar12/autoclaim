import type { Country, CountryGroup, Indicator, IndicatorHit, ObsRow } from "../types";

/** Read-only access to the public World Bank data. Implemented by Supabase and by an in-memory fixture. */
export interface DataStore {
  listCountries(): Promise<Country[]>;
  listGroups(): Promise<CountryGroup[]>;
  getIndicator(code: string): Promise<Indicator | null>;
  searchIndicators(query: string, limit: number): Promise<IndicatorHit[]>;
  getObservations(code: string, iso3: string[], start: number, end: number): Promise<ObsRow[]>;
}
export class DataError extends Error { constructor(m: string) { super(m); this.name = "DataError"; } }
