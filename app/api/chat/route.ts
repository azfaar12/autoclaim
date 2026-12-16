import { z } from "zod";
import { handleChat } from "@/lib/chat/service";
import { BACKEND_URL } from "@/lib/investigator";
import { serverClient } from "@/lib/supabase/server";
import type { StreamEvent } from "@/lib/types";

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

  const enc = new TextEncoder();
  let gate!: (status: number) => void;
  const first = new Promise<number>((r) => (gate = r));
  const stream = new ReadableStream({
    async start(controller) {
      let open = true;
      const send = (e: StreamEvent) => {
        gate(200);
        if (open) try { controller.enqueue(enc.encode(`event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`)); } catch { open = false; }
      };
      const { status } = await handleChat(db, parsed.data, send);
      gate(status);
      try { controller.close(); } catch { /* client went away; the run has still committed */ }
    },
  });
  const status = await first;
  if (status === 404) return Response.json({ error: "not_found" }, { status: 404 });
  if (status === 409) return Response.json({ error: "busy", message: "A reply is already in progress for this chat." }, { status: 409 });
  return new Response(stream, { headers: { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store, no-transform", "x-accel-buffering": "no" } });
}
