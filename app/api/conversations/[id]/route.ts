import { loadMessages } from "@/lib/chat/service";
import { serverClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

/** Another account's conversation id returns 404 (RLS filters it out, and we check ownership anyway). */
export async function GET(_: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) return Response.json({ error: "not_found" }, { status: 404 });
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  const { data: conv } = await db.from("conversations").select("id,title,saved_filters,owner_id").eq("id", id).maybeSingle();
  if (!u.user || !conv || conv.owner_id !== u.user.id) return Response.json({ error: "not_found" }, { status: 404 });
  return Response.json({ conversation: { id: conv.id, title: conv.title, saved_filters: conv.saved_filters }, messages: await loadMessages(db, id) });
}

/** Delete one of the caller's conversations. Messages, runs and events go with it (ON DELETE CASCADE); RLS plus the explicit owner check keep other accounts' ids unreachable. */
export async function DELETE(_: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) return Response.json({ error: "not_found" }, { status: 404 });
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  if (!u.user) return Response.json({ error: "unauthenticated" }, { status: 401 });
  const { data, error } = await db.from("conversations").delete().eq("id", id).eq("owner_id", u.user.id).select("id");
  if (error) return Response.json({ error: "delete_failed" }, { status: 500 });
  if (!data?.length) return Response.json({ error: "not_found" }, { status: 404 });
  return Response.json({ ok: true });
}
