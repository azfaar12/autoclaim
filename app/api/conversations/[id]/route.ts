import { BACKEND_URL } from "@/lib/investigator";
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

/**
 * Delete one of the caller's conversations. The backend does it: it deletes the chat's uploaded files and cached findings first, then the chat
 * (messages, runs, events and documents go with it by ON DELETE CASCADE). If the files cannot be deleted the chat is kept, so nothing is left behind.
 */
export async function DELETE(_: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) return Response.json({ error: "not_found" }, { status: 404 });
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  const { data: s } = await db.auth.getSession();
  if (!u.user || !s.session) return Response.json({ error: "unauthenticated" }, { status: 401 });
  let res: Response;
  try {
    res = await fetch(`${BACKEND_URL()}/v1/conversations/${id}`, { method: "DELETE", headers: { authorization: `Bearer ${s.session.access_token}` }, cache: "no-store" });
  } catch {
    return Response.json({ error: "delete_failed" }, { status: 503 });
  }
  if (res.status === 404) return Response.json({ error: "not_found" }, { status: 404 });
  if (!res.ok) return Response.json({ error: "delete_failed" }, { status: 500 });
  return Response.json({ ok: true });
}
