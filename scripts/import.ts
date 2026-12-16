import "dotenv/config";
import { createClient } from "@supabase/supabase-js";
import { CATALOG } from "../lib/import/catalog";
import { COUNTRY_ALIASES } from "../lib/aliases";
import { fetchIndicator, fetchMetadata } from "../lib/import/worldbank";

/** Repeatable World Bank import. Metadata first, then one transaction per indicator. Safe to run twice. */
async function main() {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL, key = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !key) throw new Error("Set NEXT_PUBLIC_SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in .env");
  const db = createClient(url, key, { auth: { persistSession: false } });
  const only = process.argv.slice(2);
  const targets = only.length ? CATALOG.filter((c) => only.includes(c.code)) : CATALOG;

  const { data: run, error: runErr } = await db.from("import_runs").insert({ indicators: targets.map((t) => t.code) }).select("id").single();
  if (runErr) throw new Error(`Cannot create import run (did you apply supabase/migrations?): ${runErr.message}`);
  const counts: Record<string, number> = {}; const failures: string[] = [];
  try {
    console.log("Fetching country metadata…");
    const meta = await fetchMetadata();
    const valid = new Set(meta.countries.map((c) => c.iso3));
    const { error: e1 } = await db.from("countries").upsert(meta.countries.map((c) => ({ ...c, aliases: COUNTRY_ALIASES[c.iso3] ?? [] })), { onConflict: "iso3" });
    if (e1) throw e1;
    const { data: gs, error: e2 } = await db.from("country_groups").upsert(meta.groups.map((g) => ({ name: g.name, kind: g.kind, aliases: g.aliases })), { onConflict: "name" }).select("id,name");
    if (e2) throw e2;
    const id = new Map(gs!.map((g) => [g.name, g.id]));
    const members = meta.groups.flatMap((g) => g.members.map((iso3) => ({ group_id: id.get(g.name)!, iso3 })));
    await db.from("country_group_members").delete().in("group_id", [...id.values()]);
    for (let i = 0; i < members.length; i += 1000) { const { error } = await db.from("country_group_members").insert(members.slice(i, i + 1000)); if (error) throw error; }
    console.log(`Metadata: ${meta.countries.length} countries, ${meta.groups.length} groups`);

    for (const entry of targets) {
      try {
        const d = await fetchIndicator(entry, valid);
        const { data: n, error } = await db.rpc("import_indicator", {
          p_meta: { ...entry, source_url: `https://data.worldbank.org/indicator/${entry.code}`, coverage_start: d.coverage_start, coverage_end: d.coverage_end },
          p_rows: d.rows, p_run: run.id,
        });
        if (error) throw error;
        counts[entry.code] = n as number;
        console.log(`  ✓ ${entry.code}  ${n} rows  (${d.coverage_start}-${d.coverage_end})`);
      } catch (e: any) { failures.push(`${entry.code}: ${e.message ?? e}`); console.error(`  ✗ ${entry.code}: ${e.message ?? e}  (existing rows left untouched)`); }
    }
    await db.from("import_runs").update({ finished_at: new Date().toISOString(), status: failures.length ? (Object.keys(counts).length ? "partial" : "failed") : "ok", row_counts: counts, error: failures.join("\n") || null }).eq("id", run.id);
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    console.log(`Done: ${total} rows across ${Object.keys(counts).length}/${targets.length} indicators.`);
    if (failures.length) process.exit(2);
  } catch (e: any) {
    await db.from("import_runs").update({ finished_at: new Date().toISOString(), status: "failed", row_counts: counts, error: String(e.message ?? e) }).eq("id", run.id);
    throw e;
  }
}
main().catch((e) => { console.error(e.message ?? e); process.exit(1); });
