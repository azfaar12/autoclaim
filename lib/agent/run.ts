import { ChatGroq } from "@langchain/groq";
import { AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage, type BaseMessage } from "@langchain/core/messages";
import { z } from "zod";
import { TOOLS, runTool } from "../tools";
import type { RunContext } from "../tools/context";
import type { DataBlock, SavedFilters, ValueMap } from "../types";
import { mapError } from "./errors";
import { systemPrompt } from "./prompt";
import { sanitize } from "./sanitize";

export const MAX_ROUNDS = 8;
export const RUN_TIMEOUT_MS = 60_000;

const DESCRIPTIONS: Record<string, string> = {
  resolve_countries: "Resolve country names, ISO codes, aliases or groups (South Asia, G7, lower middle income) to ISO3 codes. Max 12 countries per set.",
  search_indicators: "Find the economic indicator that matches plain words (e.g. 'cost of living'). Returns code, label, unit and coverage.",
  get_indicator_data: "Load observations for one indicator code, 1-12 ISO3 countries and a year range (span <= 35). Returns dataset_ref and value ids.",
  analyze: "Compute on a dataset_ref: peak, trough, average (shared years), change, cagr, gap (country_a minus country_b), rank. Returns value ids for each number.",
};

/** Drop schema noise the model doesn't need (saves prompt tokens on every round). */
function slim(n: any): any {
  if (Array.isArray(n)) return n.map(slim);
  if (n && typeof n === "object") {
    const o: any = {};
    for (const [k, v] of Object.entries(n)) { if (k === "additionalProperties" || k === "$schema" || k === "pattern" || k === "title") continue; o[k] = slim(v); }
    return o;
  }
  return n;
}

export function toolDefs() {
  return Object.entries(TOOLS).map(([name, d]) => {
    const { $schema, ...parameters } = z.toJSONSchema(d.schema as z.ZodType, { target: "draft-7", io: "input" }) as Record<string, unknown>;
    return { type: "function" as const, function: { name, description: DESCRIPTIONS[name], parameters: slim(parameters) } };
  });
}

export function makeModel() {
  return new ChatGroq({ apiKey: process.env.GROQ_API, model: process.env.GROQ_MODEL || "openai/gpt-oss-120b", temperature: 0.2, maxRetries: 1, maxTokens: 1200,
    ...(/gpt-oss/.test(process.env.GROQ_MODEL || "openai/gpt-oss-120b") ? { modelKwargs: { reasoning_effort: "low" } } : {}) });
}

const textOf = (c: unknown) => typeof c === "string" ? c : Array.isArray(c) ? c.map((p: any) => (typeof p === "string" ? p : p?.type === "text" ? p.text : "")).join("") : "";

export function pickValues(ctx: RunContext, used: string[], block: DataBlock | null): ValueMap {
  const keep = new Set(used);
  block?.rows.forEach((r) => r.id && keep.add(r.id));
  block?.analyses.forEach((a) => a.rows.forEach((r) => r.cells.forEach((c) => c.id && keep.add(c.id))));
  const out: ValueMap = {};
  keep.forEach((id) => { if (ctx.values[id]) out[id] = ctx.values[id]; });
  return out;
}

export interface AgentResult { content: string; followups: string[]; block: DataBlock | null; valueMap: ValueMap; filters: SavedFilters | null; violations: string[] }

export async function runAgent(opts: {
  ctx: RunContext; history: { role: "user" | "assistant"; content: string }[]; userText: string; filters?: SavedFilters | null;
  model?: { bindTools: (t: any) => any }; timeoutMs?: number;
}): Promise<AgentResult> {
  const { ctx } = opts;
  const model = (opts.model ?? makeModel()).bindTools(toolDefs());
  const base = (opts.model ?? makeModel()) as any;
  const noTools = base.bindTools(toolDefs(), { tool_choice: "none" });
  const ac = new AbortController();
  let deadline = Date.now() + (opts.timeoutMs ?? RUN_TIMEOUT_MS);
  let timer = setTimeout(() => ac.abort(), deadline - Date.now());
  const extend = (ms: number) => { clearTimeout(timer); deadline += ms; timer = setTimeout(() => ac.abort(), Math.max(1, deadline - Date.now())); }; // time spent waiting out a provider rate limit does not count
  const msgs: BaseMessage[] = [
    new SystemMessage(systemPrompt(opts.filters)),
    ...opts.history.map((m) => (m.role === "user" ? new HumanMessage(m.content) : new AIMessage(m.content))),
    new HumanMessage(opts.userText),
  ];
  try {
    let finalText = "";
    for (let round = 0; round <= MAX_ROUNDS; round++) {
      const withTools = round < MAX_ROUNDS;
      if (!withTools) msgs.push(new HumanMessage("Tool budget used up. Do not call tools. Write the final answer now from the results you already have, say what you could not cover, and use {{v:ID}} chips for every number."));
      let agg: AIMessageChunk | undefined;
      let streamed = "";
      const invoke = async () => {
        agg = undefined; streamed = "";
        const stream = await (withTools ? model : noTools).stream(msgs, { signal: ac.signal });
        for await (const chunk of stream as AsyncIterable<AIMessageChunk>) {
          agg = agg ? agg.concat(chunk) : chunk;
          const t = textOf(chunk.content);
          if (t) { streamed += t; ctx.emit({ type: "token", text: t }); }
        }
      };
      const waitIfBusy = async (first: any) => { // free-tier TPM limit: wait out short retry-afters (up to 4 times per call)
        let e = first;
        for (let attempt = 0; attempt < 4; attempt++) {
          const m = mapError(e);
          const wait = m.retry_after;
          if (m.kind !== "rate_limit" || !wait || wait > 45 || ac.signal.aborted) throw e;
          const id = `w${round}.${attempt}`;
          ctx.emit({ type: "step_started", id, tool: "wait", label: `Model is busy, retrying in ${wait}s` });
          extend((wait + 1) * 1000);
          await new Promise((res) => setTimeout(res, (wait + 1) * 1000));
          ctx.emit({ type: "step_finished", id, ok: true });
          if (streamed) ctx.emit({ type: "reset" });
          try { await invoke(); return; } catch (err) { e = err; }
        }
        throw e;
      };
      try { await invoke(); } catch (e: any) {
        if (mapError(e).kind === "rate_limit") { await waitIfBusy(e); } else
        // Groq sometimes rejects a malformed tool call (400 tool_use_failed): retry once.
        if (e?.status === 400 && /tool/i.test(String(e?.message)) && !ac.signal.aborted) { if (streamed) ctx.emit({ type: "reset" }); await invoke(); } else throw e;
      }
      const calls = agg?.tool_calls ?? [];
      if (!calls.length || !withTools) { finalText = textOf(agg?.content); if (!finalText.trim() && ctx.currentBlock()) finalText = "I loaded the data below but ran out of steps before finishing the analysis. Try a narrower question, such as one indicator at a time."; break; }
      if (streamed) ctx.emit({ type: "reset" });
      msgs.push(new AIMessage({ content: textOf(agg!.content), tool_calls: calls }));
      for (const c of calls) {
        const out = await runTool(ctx, c.name, c.args);
        msgs.push(new ToolMessage({ tool_call_id: c.id ?? c.name, name: c.name, content: JSON.stringify(out.payload) }));
        const block = ctx.currentBlock();
        if (out.ok && c.name === "get_indicator_data" && block) ctx.emit({ type: "data_block", block });
      }
    }
    const s = sanitize(finalText, ctx.values);
    const block = ctx.currentBlock();
    let filters: SavedFilters | null = null;
    if (block) filters = { indicator: block.indicator.code, indicator_label: block.indicator.label, countries: block.countries.map((c) => c.iso3), start_year: block.years[0], end_year: block.years[1] };
    const valueMap = pickValues(ctx, s.used, block);
    if (s.violations.length) console.warn("[grounding]", s.violations.join("; "));
    return { content: s.content, followups: s.followups, block, valueMap, filters, violations: s.violations };
  } finally { clearTimeout(timer); }
}
