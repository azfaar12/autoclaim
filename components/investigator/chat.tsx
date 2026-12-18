"use client";
import { ArrowUp, Check, Loader2, Paperclip, Sparkles, Square, TriangleAlert } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import type { ChatMessage, ErrorKind } from "@/lib/types";
import { splitAnswer, type InvEvent, type InvPayload } from "@/lib/investigator";
import { ErrorBox } from "./error-box";
import { Button } from "../ui/button";
import { AnswerView } from "./answer";
import { Progress, type Step } from "./progress";

const uid = () => (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`);

async function* sse(res: Response): AsyncGenerator<InvEvent> {
  const reader = res.body!.getReader(); const dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { done, value } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      const name = chunk.split("\n").find((l) => l.startsWith("event: "))?.slice(7);
      const data = chunk.split("\n").find((l) => l.startsWith("data: "));
      if (name && data) yield { type: name, ...JSON.parse(data.slice(6)) } as InvEvent;
    }
  }
}

const PHASE: Record<string, string> = {
  sales: "Reading the sales tables", filings: "Searching Ford and GM filings", quality: "Checking recalls and dealer notices", coordinator: "Planning the investigation", sql: "Querying the corpus",
};
const phase = (agent: string) => { const base = agent.replace(/ \(model agent\)/, ""); return { key: `b:${base}`, text: PHASE[base] ?? base.charAt(0).toUpperCase() + base.slice(1) }; };

export function InvestigatorChat({ conversationId, initialMessages }: { conversationId: string | null; initialMessages: ChatMessage[] }) {
  const router = useRouter();
  const [convId, setConvId] = useState(conversationId);
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages);
  const [hideFrom, setHideFrom] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState<Step[]>([]);
  const [docs, setDocs] = useState<{ id: string; file: string }[]>([]);
  const [error, setError] = useState<{ kind: ErrorKind; retry_after?: number; prompt: string; requestId: string } | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const sending = useRef(false);
  const abort = useRef<AbortController | null>(null);
  const [headline, setHeadline] = useState("");
  const [streamed, setStreamed] = useState("");
  const [greeting, setGreeting] = useState("Hello,");
  useEffect(() => { const h = new Date().getHours(); setGreeting(h < 12 ? "Good morning," : h < 18 ? "Good afternoon," : "Good evening,"); }, []);

  useEffect(() => { bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" }); }, [messages, live, error]);
  useEffect(() => { // page reopened mid-run: poll until the server-side run commits
    if (!convId || busy || !messages.some((m) => m.status === "streaming" || m.status === "pending")) return;
    const t = setInterval(async () => { const r = await fetch(`/api/conversations/${convId}`); if (r.ok) setMessages((await r.json()).messages); }, 2500);
    return () => clearInterval(t);
  }, [convId, messages, busy]);

  const reload = useCallback(async (id: string) => {
    const r = await fetch(`/api/conversations/${id}`);
    if (r.ok) setMessages((await r.json()).messages);
  }, []);

  const run = useCallback(async (prompt: string, requestId: string, retry = false) => {
    if (sending.current) return; sending.current = true;
    setBusy(true); setError(null); setLive([]); setHeadline(""); setStreamed("");
    abort.current = new AbortController();
    let id = convId;
    setHideFrom(messages.length + (retry ? 0 : 1));
    try {
      if (!id) {
        const r = await fetch("/api/conversations?kind=investigator", { method: "POST" });
        if (!r.ok) throw new Error("conv");
        id = (await r.json()).id as string; setConvId(id);
        window.history.replaceState(null, "", `/c/${id}`);
      }
      if (!retry) setMessages((m) => [...m, { id: `local-${requestId}`, role: "user", content: prompt, status: "complete", error_kind: null, data_block: null, value_map: null, followups: [], request_id: requestId, created_at: new Date().toISOString() }]);
      else setMessages((m) => m.filter((x) => !(x.role === "assistant" && x.status === "failed")));
      const res = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ conversationId: id, requestId, text: prompt, retry }), signal: abort.current.signal });
      if (res.status === 409) { setError({ kind: "provider", prompt, requestId }); return; }
      if (!res.ok || !res.body) throw new Error(String(res.status));
      const add = (l: Step) => setLive((s) => (s.some((x) => x.key === l.key) ? s.map((x) => (x.key === l.key ? l : x)) : [...s, l]));
      for await (const ev of sse(res)) {
        if (ev.type === "branch_start") add({ ...phase(ev.agent), state: "running" });
        else if (ev.type === "partial_failure") { const p = phase(ev.agent); add({ key: p.key, text: `${p.text} (took longer than expected)`, state: "partial" }); }
        else if (ev.type === "headline") { setHeadline(ev.text); setLive((l) => [...l.map((x) => (x.state === "running" ? { ...x, state: "ok" as const } : x)), { key: "write", text: "Writing the summary", state: "running" }]); }
        else if (ev.type === "token") setStreamed((t) => t + ev.text);
        else if (ev.type === "summary_replaced") setStreamed("");
        else if (ev.type === "error") setError({ kind: ev.kind, retry_after: ev.retry_after, prompt, requestId });
      }
    } catch {
      if (!abort.current?.signal.aborted) setError({ kind: "provider", prompt, requestId });   // a user stop is not an error: the server still commits the run
    } finally {
      sending.current = false;
      if (id) { await reload(id); window.dispatchEvent(new Event("conversations:changed")); router.refresh(); }   // live headline/summary stay on screen until the saved answer is loaded
      setBusy(false); setLive([]); setHeadline(""); setStreamed(""); setHideFrom(null);
    }
  }, [convId, reload, router, messages.length]);

  const ensureConv = useCallback(async (): Promise<string | null> => {
    if (convId) return convId;
    const r = await fetch("/api/conversations?kind=investigator", { method: "POST" });
    if (!r.ok) return null;
    const id = (await r.json()).id as string; setConvId(id);
    window.history.replaceState(null, "", `/c/${id}`);
    window.dispatchEvent(new Event("conversations:changed"));
    return id;
  }, [convId]);
  const attach = async () => { const id = await ensureConv(); if (id) window.dispatchEvent(new CustomEvent("ingest:open", { detail: { scope: "chat", conversationId: id } })); };
  const loadDocs = useCallback(async () => {
    if (!convId) { setDocs([]); return; }
    const r = await fetch(`/api/inv/corpus/documents?conversation_id=${convId}`).then((x) => (x.ok ? x.json() : null)).catch(() => null);
    if (r) setDocs(r.documents);
  }, [convId]);
  useEffect(() => { loadDocs(); window.addEventListener("docs:changed", loadDocs); return () => window.removeEventListener("docs:changed", loadDocs); }, [loadDocs]);
  const stop = () => abort.current?.abort();
  const send = (prompt = text) => { const p = prompt.trim(); if (!p || busy) return; setText(""); run(p, uid()); };
  const retryFor = (m: ChatMessage) => { const u = messages.find((x) => x.id === m.reply_to); if (u?.request_id) run(u.content, u.request_id, true); };
  const last = messages.at(-1);
  const empty = !messages.length && !busy;
  const pendingFail = error && !messages.some((m) => m.status === "failed");

  const composer = (
    <form onSubmit={(e) => { e.preventDefault(); send(); }} className={empty ? "" : "relative px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2 before:pointer-events-none before:absolute before:inset-x-0 before:-top-7 before:h-7 before:bg-gradient-to-t before:from-bg before:to-transparent sm:px-4"}>
      <div className={empty ? "" : "mx-auto w-full max-w-3xl"}>
        <div className="glow-wrap" data-glow={empty ? "on" : "off"}>
          <div className={`${empty ? "surface" : "glass"} rounded-3xl p-3 transition-shadow focus-within:shadow-[0_10px_34px_-14px_color-mix(in_srgb,var(--accent)_55%,transparent)]`}>
            {docs.length > 0 && (
              <ul className="mb-2 flex flex-wrap gap-1.5" aria-label="Documents attached to this chat">
                {docs.map((d) => (
                  <li key={d.id}><a href={`/api/inv/sources/${d.id}/file`} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-[16rem] items-center gap-1.5 rounded-full border border-border bg-mint/60 px-2.5 py-1 text-xs hover:bg-mint" title={`${d.file.replace(/^chat-[0-9a-f]{8}-/, "")} — only this chat can use it`}>
                    <Paperclip className="size-3 shrink-0 text-accent" aria-hidden /><span className="truncate">{d.file.replace(/^chat-[0-9a-f]{8}-/, "")}</span></a></li>))}
              </ul>)}
            <div className="flex items-start gap-2">
              <Sparkles className="mt-2.5 size-4 shrink-0 text-accent" aria-hidden />
              <label htmlFor="composer" className="sr-only">Ask a question</label>
              <textarea id="composer" rows={empty ? 3 : 1} value={text} maxLength={1000} placeholder="Ask about Ford or GM sales, recalls or filings"
                onChange={(e) => { setText(e.target.value); e.target.style.height = "auto"; e.target.style.height = Math.min(e.target.scrollHeight, 160) + "px"; }}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
                className={`min-h-11 w-full min-w-0 resize-none bg-transparent px-1 py-2 text-base placeholder:text-muted sm:text-sm focus:outline-none! focus-visible:outline-none!`} />
            </div>
            <div className="mt-1 flex items-center justify-between gap-2">
              <button type="button" onClick={attach} className="press inline-flex min-h-9 items-center gap-1.5 rounded-xl border border-border bg-card px-3 text-xs text-muted transition-colors hover:bg-mint hover:text-fg" title="Attach a document that only this chat can see"><Paperclip className="size-3.5" aria-hidden />Attach document</button>
              {busy
                ? <Button type="button" variant="outline" size="icon" className="size-10 shrink-0 rounded-xl" onClick={stop} aria-label="Stop generating"><Square className="size-4" aria-hidden /></Button>
                : <Button type="submit" variant="mint" size="icon" className="size-10 shrink-0 rounded-xl" disabled={!text.trim()} aria-label="Send"><ArrowUp className="size-5" aria-hidden /></Button>}
            </div>
          </div>
        </div>
      </div>
    </form>
  );

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-3 py-4 sm:px-4">
          {empty && (
            <div className="flex min-h-[60dvh] flex-col items-center justify-center py-6 text-center">
              <div className="orb" aria-hidden />
              <h1 className="display mt-7 text-3xl font-semibold sm:text-5xl">{greeting}<br />How can I <span className="grad-text">assist you today?</span></h1>
              <p className="mt-2 max-w-xl text-sm text-muted">Ask about Ford and GM sales, recalls and filings. Every number links to its source, and anything the documents cannot show is labelled as such.</p>
              <div className="mt-8 w-full max-w-2xl text-left">{composer}</div>
            </div>)}
          <ol className="space-y-6" aria-label="Conversation">
            {messages.map((m, i) => (hideFrom !== null && busy && m.role === "assistant" && i >= hideFrom ? null :
              <li key={m.id} className={m.role === "user" ? "flex justify-end" : ""}>
                {m.role === "user" ? <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl bg-mint px-3.5 py-2 text-sm text-fg">{m.content}</div>
                  : m.status === "streaming" || m.status === "pending" ? (busy ? null : <p className="text-sm text-muted">Working on it…</p>)
                  : m.status === "failed" ? <ErrorBox kind={m.error_kind ?? "provider"} retryAfter={m.error_detail?.retry_after} onRetry={!busy && m.id === last?.id ? () => retryFor(m) : undefined} />
                  : m.payload ? <AnswerView p={m.payload as InvPayload} followups={m.followups} canAct={!busy && m.id === last?.id} onFollowup={(q) => send(q)} />
                  : <p className="whitespace-pre-wrap text-sm">{m.content}</p>}
              </li>))}
            {busy && (
              <li aria-label="Investigation in progress" className="space-y-3">
                {headline && (splitAnswer(headline).heading ? <h2 className="headline text-lg font-semibold">{splitAnswer(headline).heading}</h2> : <p className="text-sm leading-relaxed">{headline}</p>)}
                {streamed && <section className="mb-3 mt-3 rounded-xl surface p-3" aria-label="Summary being written"><p className="whitespace-pre-wrap text-sm">{streamed}<span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-fg align-middle motion-reduce:animate-none" aria-hidden /></p></section>}
                {!streamed && <Progress steps={live} />}
              </li>)}
            {pendingFail && !busy && <li><ErrorBox kind={error!.kind} retryAfter={error!.retry_after} onRetry={() => run(error!.prompt, error!.requestId, true)} /></li>}
          </ol>
          <div ref={bottom} />
        </div>
      </div>
      {!empty && composer}
    </div>
  );
}
