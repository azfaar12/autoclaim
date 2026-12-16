import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AssistantMessage } from "../components/message";
import { csvOf } from "../components/data-block";
import { getIndicatorData } from "../lib/tools/data";
import { analyze, analyzeSchema } from "../lib/tools/analyze";
import { pickValues } from "../lib/agent/run";
import { makeCtx } from "./fixture";

describe("assistant message rendering", () => {
  it("renders verified chips, table-equivalent data, trace and follow-ups from a snapshot", async () => {
    const ctx = makeCtx();
    const d: any = await getIndicatorData(ctx, { indicator: "NY.GDP.MKTP.KD.ZG", countries: ["PAK", "IND", "BGD"], start_year: 2018, end_year: 2024 });
    const a: any = await analyze(ctx, analyzeSchema.parse({ dataset_ref: d.dataset_ref, operation: "change", from_year: 2020 }));
    const id = a.rows[0].change.id;
    const block = ctx.currentBlock()!;
    const html = renderToStaticMarkup(<AssistantMessage canAct highlight={null} onChip={() => {}} onFollowup={() => {}} onRetry={() => {}}
      m={{ id: "m", role: "assistant", content: `India moved most: {{v:${id}}} since 2020.`, status: "complete", error_kind: null, data_block: block, value_map: pickValues(ctx, [id], block), followups: ["Only from 2020"], created_at: "", tool_runs: [{ seq: 1, tool_name: "analyze", args: {}, status: "ok", duration_ms: 3, result_meta: { operation: "change", rows: 3, years_used: "2018-2024" } }] }} />);
    expect(html).toContain("verified");
    expect(html).toContain("Tool-call trace");
    expect(html).toContain("Only from 2020");
    expect(html).toContain("Missing years");
    expect(csvOf(block).split("\n").length).toBe(1 + 3 * 7);
  });
  it("renders failed messages with Retry", () => {
    const html = renderToStaticMarkup(<AssistantMessage canAct highlight={null} onChip={() => {}} onFollowup={() => {}} onRetry={() => {}}
      m={{ id: "m", role: "assistant", content: "", status: "failed", error_kind: "rate_limit", error_detail: { retry_after: 22 }, data_block: null, value_map: null, followups: [], created_at: "" }} />);
    expect(html).toContain("model is busy");
    expect(html).toContain("Retry");
    expect(html).not.toMatch(/gsk_/);
  });
});
