export type UnitType = "percent" | "currency" | "count" | "years" | "rate";
export type ErrorKind = "validation" | "usage_limit" | "rate_limit" | "provider" | "data";

export interface Indicator {
  code: string; label: string; short_label: string; unit: string; unit_type: UnitType;
  description: string; synonyms: string[]; source_url: string;
  coverage_start: number | null; coverage_end: number | null;
}
export interface Country { iso3: string; iso2: string | null; name: string; aliases: string[]; region: string | null; income_group: string | null }
export interface CountryGroup { name: string; kind: "region" | "income" | "custom"; aliases: string[]; members: string[] }
export interface ObsRow { iso3: string; year: number; value: number | null }
export interface IndicatorHit { code: string; label: string; unit: string; coverage_start: number | null; coverage_end: number | null; matched: string; rank: number }

/** Value registered by a tool; rendered by the UI as a verified chip. */
export interface ValueEntry {
  id: string; value: number; display: string; unit: string; label: string;
  iso3?: string; year?: number; call: number; tool: string;
}
export type ValueMap = Record<string, ValueEntry>;

export interface DataRow { iso3: string; name: string; year: number; value: number | null; id: string | null }
export interface AnalysisTable {
  title: string; columns: string[];
  rows: { key: string; cells: { text: string; id?: string }[] }[];
  note?: string;
}
export interface DataBlock {
  kind: "line" | "bar" | "stat";
  indicator: { code: string; label: string; unit: string; unit_type: UnitType; source_url: string };
  countries: { iso3: string; name: string }[];
  years: [number, number];
  rows: DataRow[];
  missing: Record<string, number[]>;
  call: number;
  analyses: AnalysisTable[];
}
export interface ToolTrace {
  seq: number; tool_name: string; args: Record<string, unknown>; status: "ok" | "error";
  duration_ms: number; result_meta: Record<string, unknown>;
}
export interface SavedFilters { indicator?: string; indicator_label?: string; countries?: string[]; start_year?: number; end_year?: number }

export interface ChatMessage {
  id: string; role: "user" | "assistant"; content: string; status: "pending" | "streaming" | "complete" | "failed";
  error_kind: ErrorKind | null; error_detail?: { retry_after?: number; message?: string } | null;
  data_block: DataBlock | null; value_map: ValueMap | null; followups: string[]; request_id?: string | null;
  reply_to?: string | null; created_at: string; tool_runs?: ToolTrace[]; payload?: unknown; payload_version?: number | null;
}

export type StreamEvent =
  | { type: "step_started"; id: string; label: string; tool: string }
  | { type: "step_finished"; id: string; ok: boolean; label?: string }
  | { type: "token"; text: string }
  | { type: "reset" }
  | { type: "data_block"; block: DataBlock }
  | { type: "error"; kind: ErrorKind; message: string; retry_after?: number }
  | { type: "done"; message: ChatMessage };
