import type { SupabaseClient } from "@supabase/supabase-js";
import { expandTokens } from "../agent/sanitize";
import { mapError, ERROR_TEXT, type MappedError } from "../agent/errors";
import { runAgent } from "../agent/run";
import { SupabaseStore } from "../store/supabase";
import { RunContext } from "../tools/context";
import type { ChatMessage, ErrorKind, SavedFilters, StreamEvent } from "../types";
import { usageLimit } from "../env";

const MSG_COLS = "id,role,content,status,error_kind,error_detail,data_block,value_map,followups,request_id,reply_to,created_at,payload,payload_version";

export async function loadMessages(db: SupabaseClient, conversationId: string): Promise<ChatMessage[]> {
  const { data: msgs } = await db.from("messages").select(MSG_COLS).eq("conversation_id", conversationId).order("created_at", { ascending: true }).limit(500);
  const { data: runs } = await db.from("tool_runs").select("message_id,seq,tool_name,args,status,duration_ms,result_meta").eq("conversation_id", conversationId).order("seq", { ascending: true });
  const by = new Map<string, any[]>();
  for (const r of runs ?? []) (by.get(r.message_id) ?? by.set(r.message_id, []).get(r.message_id)!).push(r);
  return (msgs ?? []).map((m: any) => ({ ...m, tool_runs: by.get(m.id) ?? [] }));
}

export interface ChatInput { conversationId: string; requestId: string; text: string; retry?: boolean }
type Send = (e: StreamEvent) => void;

async function fail(db: SupabaseClient, convId: string, messageId: string, err: MappedError, trace: any[] = []) {
  await db.from("messages").update({ status: "failed", error_kind: err.kind, error_detail: { message: err.message, retry_after: err.retry_after } }).eq("id", messageId);
  if (trace.length) await db.from("tool_runs").delete().eq("message_id", messageId).then(() =>
    db.from("tool_runs").insert(trace.map((t) => ({ conversation_id: convId, message_id: messageId, seq: t.seq, tool_name: t.tool_name, args: t.args, status: t.status, duration_ms: t.duration_ms, result_meta: t.result_meta }))));
  await db.rpc("release_run_lock", { p_conversation: convId });
}

/** One chat turn: dedupe, lock, run the agent, stream events, commit once. */
export async function handleChat(db: SupabaseClient, input: ChatInput, send: Send): Promise<{ status: number }> {
  const { conversationId, requestId, text } = input;
  const { data: conv } = await db.from("conversations").select("id,saved_filters,title").eq("id", conversationId).maybeSingle();
  if (!conv) return { status: 404 };

  // 1) dedupe by request_id
  let { data: user } = await db.from("messages").select("id").eq("conversation_id", conversationId).eq("request_id", requestId).maybeSingle();
  let reply: any = null;
  if (user) {
    const { data } = await db.from("messages").select(MSG_COLS).eq("conversation_id", conversationId).eq("reply_to", user.id).maybeSingle();
    reply = data;
    if (reply?.status === "complete" || (reply?.status === "failed" && !input.retry)) {
      const [m] = (await loadMessages(db, conversationId)).filter((x) => x.id === reply.id);
      if (m.status === "failed") send({ type: "error", kind: m.error_kind ?? "provider", message: ERROR_TEXT[m.error_kind ?? "provider"], retry_after: m.error_detail?.retry_after });
      send({ type: "done", message: m });
      return { status: 200 };
    }
  }

  // 2) per-conversation lock (rejects overlapping sends)
  const { data: locked } = await db.rpc("acquire_run_lock", { p_conversation: conversationId, p_seconds: 90 });
  if (!locked) return { status: 409 };

  let assistantId: string | undefined;
  const ctx = new RunContext(new SupabaseStore(db), send);
  try {
    if (!user) {
      const ins = await db.from("messages").insert({ conversation_id: conversationId, role: "user", content: text, request_id: requestId, status: "complete" }).select("id").single();
      if (ins.error) { await db.rpc("release_run_lock", { p_conversation: conversationId }); return { status: 409 }; }
      user = ins.data;
    }
    if (reply) {
      assistantId = reply.id;
      await db.from("messages").update({ status: "streaming", error_kind: null, error_detail: null, content: "" }).eq("id", reply.id);
    } else {
      const a = await db.from("messages").insert({ conversation_id: conversationId, role: "assistant", content: "", status: "streaming", reply_to: user!.id }).select("id").single();
      if (a.error) throw a.error;
      assistantId = a.data.id;
    }
    // usage limit
    const { data: usage, error: uerr } = await db.rpc("bump_usage", { p_limit: usageLimit() });
    if (uerr) throw uerr;
    if (!usage.allowed) {
      const secs = Math.max(1, Math.round((new Date(usage.reset_at).getTime() - Date.now()) / 1000));
      const err: MappedError = { kind: "usage_limit", message: ERROR_TEXT.usage_limit, retry_after: secs };
      await fail(db, conversationId, assistantId!, err);
      send({ type: "error", ...err });
      return { status: 200 };
    }
    await new SupabaseStore(db).listCountries(); // throws DataError when nothing has been imported

    // context: last ~10 relevant messages
    const { data: prior } = await db.from("messages").select("role,content,value_map,status,created_at,id").eq("conversation_id", conversationId).eq("status", "complete").neq("id", user!.id).order("created_at", { ascending: false }).limit(10);
    const history = (prior ?? []).reverse().filter((m: any) => m.content).map((m: any) => ({ role: m.role, content: expandTokens(m.content, m.value_map) }));

    const result = await runAgent({ ctx, history, userText: text, filters: (conv.saved_filters ?? {}) as SavedFilters });
    if (!result.content) throw Object.assign(new Error("empty answer"), { status: 502 });
    const { error: cerr } = await db.rpc("commit_run", {
      p_conversation: conversationId, p_message: assistantId, p_content: result.content, p_followups: result.followups,
      p_data_block: result.block, p_value_map: result.valueMap, p_tool_runs: ctx.trace, p_filters: result.filters,
    });
    if (cerr) throw cerr;
    if (conv.title === "New chat") await db.from("conversations").update({ title: text.slice(0, 60) }).eq("id", conversationId);
    const [m] = (await loadMessages(db, conversationId)).filter((x) => x.id === assistantId);
    send({ type: "done", message: m });
  } catch (e) {
    const err = mapError(e);
    console.error("[chat] run failed:", err.kind, (e as Error)?.message?.slice(0, 200));
    if (assistantId) await fail(db, conversationId, assistantId, err, ctx.trace);
    else await db.rpc("release_run_lock", { p_conversation: conversationId });
    send({ type: "error", ...err });
  }
  return { status: 200 };
}
