import type { ZodType } from "zod";
import { analyze, analyzeSchema } from "./analyze";
import { RunContext, ToolError } from "./context";
import { getIndicatorData, dataSchema } from "./data";
import { resolveCountries, resolveSchema } from "./resolve";
import { searchIndicators, searchSchema } from "./search";
import { DataError } from "../store/types";

export const TOOL_TIMEOUT_MS = 10_000;

interface Def { schema: ZodType<any>; run: (ctx: RunContext, a: any) => Promise<any>; label: (a: any) => string; done: (r: any) => string; meta: (r: any) => Record<string, unknown> }

export const TOOLS: Record<string, Def> = {
  resolve_countries: {
    schema: resolveSchema, run: resolveCountries,
    label: (a) => `Resolving ${a.names?.join(", ")}`,
    done: (r) => r.error ? `Too many countries (${r.iso3.length})` : r.groups.length ? `Resolved ${r.groups.map((g: any) => `${g.group} (${g.n} countries)`).join(", ")}` : `Resolved ${r.iso3.length} ${r.iso3.length === 1 ? "country" : "countries"}`,
    meta: (r) => ({ resolved: r.iso3, groups: r.groups.map((g: any) => g.group), unresolved: (r.unresolved ?? []).map((u: any) => u.input) }),
  },
  search_indicators: {
    schema: searchSchema, run: searchIndicators,
    label: () => "Finding the right indicator",
    done: (r) => r.indicators.length ? `Found ${r.indicators[0].label}` : "No matching indicator",
    meta: (r) => ({ matches: r.indicators.map((i: any) => i.code) }),
  },
  get_indicator_data: {
    schema: dataSchema, run: getIndicatorData,
    label: (a) => `Loading ${a.indicator} ${a.start_year}-${a.end_year}`,
    done: (r) => `Loaded ${r.indicator.label} ${r.filters.start_year}-${r.filters.end_year}`,
    meta: (r) => ({ dataset_ref: r.dataset_ref, rows: Object.values<any>(r.series).reduce((n, s) => n + (s.points?.length ?? s.n ?? 0), 0), countries: r.filters.countries, notes: r.notes }),
  },
  analyze: {
    schema: analyzeSchema, run: analyze,
    label: (a) => `Computing ${a.operation}${a.from_year ? ` from ${a.from_year}` : ""}`,
    done: (r) => `Computed ${r.operation} for ${r.countries_used} ${r.countries_used === 1 ? "row" : "rows"}`,
    meta: (r) => ({ operation: r.operation, years_used: r.years_used, rows: r.rows.length, unavailable: r.unavailable }),
  },
};

export type ToolOutcome = { ok: boolean; payload: unknown };

/** Same wrapper for every call: validate (Zod), run with timeout, trace, emit step events. */
export async function runTool(ctx: RunContext, name: string, rawArgs: unknown): Promise<ToolOutcome> {
  const def = TOOLS[name];
  const seq = ++ctx.call;
  const stepId = `s${seq}`;
  const t0 = Date.now();
  const args = (rawArgs && typeof rawArgs === "object" ? rawArgs : {}) as Record<string, unknown>;
  ctx.emit({ type: "step_started", id: stepId, tool: name, label: def ? def.label(args) : name });
  const finish = (ok: boolean, payload: unknown, meta: Record<string, unknown>, label?: string): ToolOutcome => {
    ctx.trace.push({ seq, tool_name: name, args, status: ok ? "ok" : "error", duration_ms: Date.now() - t0, result_meta: meta });
    ctx.emit({ type: "step_finished", id: stepId, ok, label });
    return { ok, payload };
  };
  if (!def) return finish(false, { error: "unknown_tool", message: `No tool named ${name}` }, { error: "unknown_tool" });
  const parsed = def.schema.safeParse(rawArgs);
  if (!parsed.success) {
    const msg = parsed.error.issues.map((i) => `${i.path.join(".") || "input"}: ${i.message}`).join("; ");
    return finish(false, { error: "invalid_arguments", message: msg }, { error: msg }, `Invalid arguments for ${name}`);
  }
  try {
    const result = await Promise.race([
      def.run(ctx, parsed.data),
      new Promise((_, rej) => setTimeout(() => rej(new ToolError("timeout", `${name} timed out after ${TOOL_TIMEOUT_MS / 1000}s`)), TOOL_TIMEOUT_MS)),
    ]);
    const hardFail = (result as any)?.error;
    return finish(!hardFail, result, def.meta(result), def.done(result));
  } catch (e) {
    if (e instanceof DataError) throw e; // import/db problem: fails the run with error_kind=data
    if (e instanceof ToolError) return finish(false, { error: e.code, message: e.message, ...e.extra }, { error: e.code, message: e.message }, e.message);
    throw e;
  }
}
