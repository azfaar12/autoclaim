import { BACKEND_URL } from "@/lib/investigator";
import { serverClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/** Read-only proxy for source documents, extracted tables, passages and the corpus summary. Allow-listed paths only; the browser sends source ids, never file paths. */
const ALLOWED = [
  /^corpus\/summary$/,
  /^corpus\/documents(\/status)?$/,
  /^sources\/[0-9a-f-]{36}\/(file|table|passage)$/i,
  /^sources\/[0-9a-f-]{36}\/page\/\d{1,3}\.png$/i,
];

export async function GET(req: Request, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  const rel = path.join("/");
  if (!ALLOWED.some((r) => r.test(rel))) return Response.json({ error: "not_found" }, { status: 404 });
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  const { data: s } = await db.auth.getSession();
  if (!u.user || !s.session) return Response.json({ error: "unauthenticated" }, { status: 401 });
  const qs = new URL(req.url).search;
  let res: Response;
  try {
    res = await fetch(`${BACKEND_URL()}/v1/${rel}${qs}`, { headers: { authorization: `Bearer ${s.session.access_token}` }, cache: "no-store", signal: req.signal });
  } catch {
    return Response.json({ error: "backend_unavailable" }, { status: 503 });
  }
  const headers = new Headers();
  for (const h of ["content-type", "content-security-policy", "content-disposition", "x-content-type-options", "cache-control"]) {
    const v = res.headers.get(h); if (v) headers.set(h, v);
  }
  return new Response(res.body, { status: res.status, headers });
}
