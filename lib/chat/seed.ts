import type { SupabaseClient } from "@supabase/supabase-js";
import { pickValues } from "../agent/run";
import { SupabaseStore } from "../store/supabase";
import { runTool } from "../tools";
import { RunContext } from "../tools/context";

/** Builds the guest demo conversation from real rows by running the tools directly (no model involved). */
export async function seedDemoConversation(db: SupabaseClient): Promise<string> {
  const store = new SupabaseStore(db);
  const ctx = new RunContext(store);
  const res: any = (await runTool(ctx, "resolve_countries", { names: ["South Asia"] })).payload;
  const ind: any = (await runTool(ctx, "search_indicators", { query: "economic growth", limit: 1 })).payload;
  const code = ind.indicators?.[0]?.code;
  if (!res.iso3?.length || !code) throw Object.assign(new Error("no data"), { name: "DataError" });
  const cov = String(ind.indicators[0].coverage).split("-").map(Number);
  const end = cov[1] || new Date().getFullYear() - 1;
  const data: any = (await runTool(ctx, "get_indicator_data", { indicator: code, countries: res.iso3.slice(0, 12), start_year: 2018, end_year: end })).payload;
  if (data.error) throw new Error(data.message);
  const an: any = (await runTool(ctx, "analyze", { dataset_ref: data.dataset_ref, operation: "change", from_year: 2020, to_year: end })).payload;
  const rows = (an.rows ?? []) as any[];
  const top = rows[0], low = rows.at(-1);
  const label = data.indicator.label;
  const content = top && low && top !== low
    ? `Here is an example of what EconCompare does. Looking at ${label} for South Asia, ${top.name} moved the most between 2020 and ${end}: ${top.from.year === 2020 ? "from" : "starting at"} {{v:${top.from.id}}} to {{v:${top.to.id}}}, a change of {{v:${top.change.id}}}. ${low.name} moved the least, from {{v:${low.from.id}}} to {{v:${low.to.id}}} ({{v:${low.change.id}}}). Open the tool-call trace to see how each number was produced, and click any green number to find its row.`
    : `Here is an example of what EconCompare does for ${label} in South Asia. Open the tool-call trace to see how each number was produced.`;
  const block = ctx.currentBlock();
  const { data: conv, error } = await db.from("conversations").insert({ title: "Example: South Asia after COVID" }).select("id").single();
  if (error) throw error;
  await db.from("messages").insert({ conversation_id: conv.id, role: "user", content: "How did South Asia's economies recover after COVID?", request_id: "seed-user", status: "complete" });
  const { data: u } = await db.from("messages").select("id").eq("conversation_id", conv.id).eq("request_id", "seed-user").single();
  const { data: a, error: aerr } = await db.from("messages").insert({ conversation_id: conv.id, role: "assistant", content: "", status: "streaming", reply_to: u!.id }).select("id").single();
  if (aerr) throw aerr;
  const used = [...content.matchAll(/\{\{v:([\w-]+)\}\}/g)].map((m) => m[1]);
  const { error: cerr } = await db.rpc("commit_run", {
    p_conversation: conv.id, p_message: a!.id, p_content: content,
    p_followups: ["Which of them had the highest average inflation over the same years?", "Only from 2020", "Add Pakistan and Sri Lanka's debt to GDP"],
    p_data_block: block, p_value_map: pickValues(ctx, used, block), p_tool_runs: ctx.trace,
    p_filters: { indicator: code, indicator_label: label, countries: res.iso3, start_year: 2018, end_year: end },
  });
  if (cerr) throw cerr;
  return conv.id;
}
