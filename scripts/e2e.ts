import "dotenv/config";
import { createClient } from "@supabase/supabase-js";
import { handleChat } from "../lib/chat/service";
import { seedDemoConversation } from "../lib/chat/seed";
import { SupabaseStore } from "../lib/store/supabase";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL!, key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY!;
async function user() { const c = createClient(url, key, { auth: { persistSession: false } }); const { error } = await c.auth.signInAnonymously(); if (error) throw error; return c; }

async function main() {
  const a = await user(), b = await user();
  console.log("search 'cost of living':", (await new SupabaseStore(a).searchIndicators("cost of living", 2)).map((h) => h.code));
  const seeded = await seedDemoConversation(a);
  const { data: sm } = await a.from("messages").select("content,status,data_block").eq("conversation_id", seeded).eq("role", "assistant").single();
  console.log("seed:", sm!.status, sm!.content.slice(0, 120), "block rows:", (sm!.data_block as any)?.rows?.length);
  const { data: other } = await b.from("conversations").select("id").eq("id", seeded);
  console.log("RLS other user sees seeded conv:", other?.length, "(expect 0)");

  const { data: conv } = await a.from("conversations").insert({}).select("id").single();
  const events: string[] = [];
  const send = (e: any) => { if (e.type !== "token") events.push(e.type + (e.label ? `:${e.label}` : "")); if (e.type === "error") console.log("ERROR EVENT", e); };
  const t0 = Date.now();
  await handleChat(a, { conversationId: conv!.id, requestId: "req-aaaa-0001", text: "How did South Asia's economies recover after COVID?" }, send);
  console.log("events:", events.join(" | "), `${Date.now() - t0}ms`);
  const { data: msgs } = await a.from("messages").select("role,status,content,value_map,followups").eq("conversation_id", conv!.id).order("created_at");
  console.log(msgs!.map((m) => `${m.role}/${m.status}`), "\n", msgs![1]?.content?.slice(0, 400), "\nfollowups", msgs![1]?.followups);
  const { count } = await a.from("tool_runs").select("*", { count: "exact", head: true }).eq("conversation_id", conv!.id);
  const { data: c2 } = await a.from("conversations").select("saved_filters,title,run_lock_until").eq("id", conv!.id).single();
  console.log("tool_runs:", count, "filters:", JSON.stringify(c2));
  // duplicate send returns the same reply, one user message
  const ev2: string[] = []; await handleChat(a, { conversationId: conv!.id, requestId: "req-aaaa-0001", text: "How did South Asia's economies recover after COVID?" }, (e) => ev2.push(e.type));
  const { count: n } = await a.from("messages").select("*", { count: "exact", head: true }).eq("conversation_id", conv!.id);
  console.log("duplicate ->", ev2.join(","), "messages:", n, "(expect 2)");
  const r = await handleChat(b, { conversationId: conv!.id, requestId: "req-bbbb-0001", text: "hi" }, () => {});
  console.log("other user chat status:", r.status, "(expect 404)");
}
main().catch((e) => { console.error(e); process.exit(1); });
