import { z } from "zod";
import { BACKEND_URL } from "@/lib/investigator";
import { serverClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const maxDuration = 120;
export const dynamic = "force-dynamic";

const body = z.object({
  conversationId: z.string().uuid(),
  requestId: z.string().min(8).max(64),
  text: z.string().trim().min(1).max(1000),
  retry: z.boolean().optional(),
});

/** Thin authenticated proxy: the browser never sees the backend URL or any provider key; FastAPI re-verifies the token and ownership. */
async function proxyInvestigator(token: string, d: z.infer<typeof body>, signal: AbortSignal) {
  let res: Response;
  try {
    res = await fetch(`${BACKEND_URL()}/v1/investigations`, {
      method: "POST", signal, cache: "no-store",
      headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
      body: JSON.stringify({ conversation_id: d.conversationId, request_id: d.requestId, message: d.text, retry: d.retry ?? false }),
    });
  } catch {
    return Response.json({ error: "backend_unavailable", message: "The investigation service is not reachable. Try again shortly." }, { status: 503 });
  }
  if (res.status === 404) return Response.json({ error: "not_found" }, { status: 404 });
  if (res.status === 409) return Response.json({ error: "busy", message: "A reply is already in progress for this chat." }, { status: 409 });
  if (res.status === 401) return Response.json({ error: "unauthenticated" }, { status: 401 });
  if (!res.ok || !res.body) return Response.json({ error: "backend_error" }, { status: 502 });
  return new Response(res.body, { headers: { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store, no-transform", "x-accel-buffering": "no" } });
}

export async function POST(req: Request) {
  const parsed = body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return Response.json({ error: "validation", message: "Type a question of up to 1000 characters." }, { status: 400 });
  const db = await serverClient();
  const { data } = await db.auth.getUser();
  if (!data.user) return Response.json({ error: "unauthenticated" }, { status: 401 });

  const { data: conv } = await db.from("conversations").select("kind").eq("id", parsed.data.conversationId).maybeSingle();
  if (conv?.kind === "investigator") {
    const { data: s } = await db.auth.getSession();
    if (!s.session?.access_token) return Response.json({ error: "unauthenticated" }, { status: 401 });
    return proxyInvestigator(s.session.access_token, parsed.data, req.signal);
  }

  return Response.json({ error: "legacy_chat", message: "This chat is from an earlier version and can no longer be continued. Start a new chat." }, { status: 409 });
}
