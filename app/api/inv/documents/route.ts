import { BACKEND_URL } from "@/lib/investigator";
import { serverClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const MAX = 26 * 1024 * 1024;

/** Forwards one multipart upload to the backend with the user's token. The browser never sees the backend URL or any key. */
export async function POST(req: Request) {
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  const { data: s } = await db.auth.getSession();
  if (!u.user || !s.session) return Response.json({ detail: "unauthenticated" }, { status: 401 });
  const len = Number(req.headers.get("content-length") ?? 0);
  if (len > MAX) return Response.json({ detail: "The file is larger than 25 MB." }, { status: 413 });
  let res: Response;
  try {
    res = await fetch(`${BACKEND_URL()}/v1/corpus/documents`, {
      method: "POST", headers: { authorization: `Bearer ${s.session.access_token}`, "content-type": req.headers.get("content-type") ?? "" },
      body: await req.arrayBuffer(), cache: "no-store", signal: AbortSignal.timeout(240_000),
    });
  } catch {
    return Response.json({ detail: "The backend is not reachable." }, { status: 503 });
  }
  return new Response(res.body, { status: res.status, headers: { "content-type": res.headers.get("content-type") ?? "application/json" } });
}
