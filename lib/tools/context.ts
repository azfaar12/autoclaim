import type { DataStore } from "../store/types";
import type { AnalysisTable, DataBlock, StreamEvent, ToolTrace, UnitType, ValueMap } from "../types";

export interface Dataset {
  ref: string; code: string; label: string; unit: string; unit_type: UnitType; source_url: string;
  start: number; end: number; call: number;
  countries: { iso3: string; name: string }[];
  series: Map<string, Map<number, { v: number | null; id: string | null }>>;
  block: DataBlock;
}

/** Everything one agent run holds in memory: value IDs, dataset refs, trace. Never shared across runs. */
export class RunContext {
  values: ValueMap = {};
  datasets = new Map<string, Dataset>();
  analyses = new Map<string, AnalysisTable[]>();
  lastRef: string | null = null;
  trace: ToolTrace[] = [];
  call = 0;
  private v = 0;
  private ds = 0;
  constructor(public store: DataStore, public emit: (e: StreamEvent) => void = () => {}, public now: () => number = Date.now) {}

  newRef() { return `ds_${++this.ds}`; }
  addValue(e: { value: number; display: string; unit: string; label: string; iso3?: string; year?: number; tool: string }): string {
    const id = `v_${++this.v}`;
    this.values[id] = { id, call: this.call, ...e };
    return id;
  }
  currentBlock(): DataBlock | null {
    if (!this.lastRef) return null;
    const ds = this.datasets.get(this.lastRef)!;
    return { ...ds.block, analyses: this.analyses.get(ds.ref) ?? [] };
  }
}

export class ToolError extends Error {
  constructor(public code: string, message: string, public extra: Record<string, unknown> = {}) { super(message); }
}
