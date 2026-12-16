import "dotenv/config";
import { createClient } from "@supabase/supabase-js";
const url = process.env.NEXT_PUBLIC_SUPABASE_URL!, key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY!;
const BASE = "http://localhost:3000";
async function main() {
  const c = createClient(url, key, { auth: { persistSession: false } });
  const { data, error } = await c.auth.signInAnonymously(); if (error) throw error;
  const ref = new URL(url).hostname.split(".")[0];
  const cookie = `sb-${ref}-auth-token=base64-${Buffer.from(JSON.stringify(data.session)).toString("base64url")}`;
  const h = { cookie, "content-type": "application/json" };
  const g = await (await fetch(`${BASE}/api/guest`, { method: "POST", headers: h })).json(); console.log("guest:", g);
  const list = await (await fetch(`${BASE}/api/conversations`, { headers: h })).json(); console.log("list:", list.conversations.map((x: any) => x.title));
  const detail = await fetch(`${BASE}/api/conversations/${g.id}`, { headers: h }); const d = await detail.json(); console.log("detail:", detail.status, d.messages.length, "tool_runs", d.messages[1].tool_runs.length);
  const page = await fetch(`${BASE}/c/${g.id}`, { headers: h }); console.log("page:", page.status);
  console.log("starters:", JSON.stringify((await (await fetch(`${BASE}/api/starters`, { headers: h })).json()).starters.map((s: any) => s.spark.length)));
  const nf = await fetch(`${BASE}/api/conversations/00000000-0000-0000-0000-000000000000`, { headers: h }); console.log("foreign id:", nf.status);
  const res = await fetch(`${BASE}/api/chat`, { method: "POST", headers: h, body: JSON.stringify({ conversationId: g.id, requestId: "http-check-0001", text: "Which of them had the highest average inflation over the same years?" }) });
  console.log("chat:", res.status, res.headers.get("content-type"));
  const txt = await res.text(); const evs = [...txt.matchAll(/^event: (\w+)/gm)].map((m) => m[1]);
  console.log("events:", [...new Set(evs)].join(","), "| last:", txt.trim().split("\n\n").at(-1)?.slice(0, 300));
}
main().catch((e) => { console.error(e); process.exit(1); });
