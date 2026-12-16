import { serverClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

export async function GET() {
  const db = await serverClient();
  const { data, error } = await db.from("conversations").select("id,title,updated_at").order("updated_at", { ascending: false }).limit(50);
  if (error) return Response.json({ error: "server" }, { status: 500 });
  return Response.json({ conversations: data });
}

export async function POST(req: Request) {
  const kind = new URL(req.url).searchParams.get("kind") === "econ" ? "econ" : "investigator";
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  if (!u.user) return Response.json({ error: "unauthenticated" }, { status: 401 });
  const { data, error } = await db.from("conversations").insert({ owner_id: u.user.id, kind }).select("id").single();
  if (error) return Response.json({ error: "server" }, { status: 500 });
  return Response.json({ id: data.id });
}
