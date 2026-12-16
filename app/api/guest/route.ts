import { serverClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";
export const maxDuration = 30;

/** After signInAnonymously on the client: reuse the guest's latest conversation if any; otherwise land on the starter screen. */
export async function POST() {
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  if (!u.user) return Response.json({ error: "unauthenticated" }, { status: 401 });
  const { data: existing } = await db.from("conversations").select("id").limit(1);
  if (existing?.length) return Response.json({ id: existing[0].id });
  return Response.json({ id: null });
}
