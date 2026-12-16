import "dotenv/config";
import { CATALOG } from "../lib/import/catalog";
import { fetchIndicator, fetchMetadata } from "../lib/import/worldbank";
import { MemoryStore } from "../lib/store/memory";
import { RunContext } from "../lib/tools/context";
import { runAgent } from "../lib/agent/run";

/** Live end-to-end check of the agent against real World Bank data held in memory (no Supabase needed). */
async function main() {
  const q = process.argv.slice(2).join(" ") || "How did South Asia's economies recover after COVID?";
  console.log("Fetching a few indicators from the World Bank…");
  const meta = await fetchMetadata();
  const valid = new Set(meta.countries.map((c) => c.iso3));
  const wanted = ["NY.GDP.MKTP.KD.ZG", "FP.CPI.TOTL.ZG", "SP.POP.TOTL", "GC.DOD.TOTL.GD.ZS"];
  const inds = CATALOG.filter((c) => wanted.includes(c.code));
  const obs: any[] = []; const full: any[] = [];
  for (const e of inds) { const d = await fetchIndicator(e, valid); full.push({ ...e, source_url: `https://data.worldbank.org/indicator/${e.code}`, coverage_start: d.coverage_start, coverage_end: d.coverage_end }); d.rows.forEach((r) => obs.push({ ...r, code: e.code })); }
  const store = new MemoryStore(meta.countries as any, meta.groups as any, full, obs);
  const ctx = new RunContext(store, (e) => { if (e.type.startsWith("step")) console.log("  •", JSON.stringify(e)); });
  const t0 = Date.now();
  const r = await runAgent({ ctx, history: [], userText: q, timeoutMs: 180_000 });
  console.log("\nANSWER:\n" + r.content, "\nFOLLOWUPS:", r.followups, "\nVIOLATIONS:", r.violations);
  console.log("BLOCK:", r.block?.kind, r.block?.indicator.code, r.block?.countries.map((c) => c.iso3).join(","), "analyses:", r.block?.analyses.map((a) => a.title));
  console.log("TRACE:", ctx.trace.map((t) => `${t.tool_name}(${t.duration_ms}ms,${t.status})`).join(" -> "), `total ${Date.now() - t0}ms`);
}
main().catch((e) => { console.error(e); process.exit(1); });
