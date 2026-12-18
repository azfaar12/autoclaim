import type { SupabaseClient } from "@supabase/supabase-js";
import type { ChatMessage } from "../types";

const MSG_COLS = "id,role,content,status,error_kind,error_detail,data_block,value_map,followups,request_id,reply_to,created_at,payload,payload_version";

export async function loadMessages(db: SupabaseClient, conversationId: string): Promise<ChatMessage[]> {
  const { data: msgs } = await db.from("messages").select(MSG_COLS).eq("conversation_id", conversationId).order("created_at", { ascending: true }).limit(500);
  return (msgs ?? []).map((m: any) => ({ ...m, tool_runs: [] }));
}
