"use client";
import { ArrowUp } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import type { ChatMessage, DataBlock, ErrorKind, StreamEvent } from "@/lib/types";
import { AssistantMessage, ErrorBox, RichText, Steps, type Highlight, type LiveStep } from "./message";
import { Sparkline } from "./sparkline";
import { Button } from "./ui/button";

interface Starter { prompt: string; label: string; spark: { year: number; value: number }[] }
const uid = () => (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`);

async function* sse(res: Response): AsyncGenerator<StreamEvent> {
  const reader = res.body!.getReader(); const dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { done, value } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      const data = chunk.split("\n").find((l) => l.startsWith("data: "));
      if (data) yield JSON.parse(data.slice(6));
    }
  }
}

export function Chat({ conversationId, initialMessages }: { conversationId: string | null; initialMessages: ChatMessage[] }) {
  const router = useRouter();
  const [convId, setConvId] = useState(conversationId);
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState<LiveStep[]>([]);
  const [live, setLive] = useState("");
  const [liveBlock, setLiveBlock] = useState<DataBlock | null>(null);
  const [error, setError] = useState<{ kind: ErrorKind; retry_after?: number; prompt: string; requestId: string } | null>(null);
  const [highlight, setHighlight] = useState<Highlight>(null);
  const [starters, setStarters] = useState<Starter[] | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const sending = useRef(false);

  useEffect(() => { bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" }); }, [messages, live, steps, error]);
  useEffect(() => {
    if (messages.length || convId) return;
    fetch("/api/starters").then((r) => r.json()).then((d) => setStarters(d.starters)).catch(() => setStarters([]));
  }, [messages.length, convId]);
  useEffect(() => { // resume display if the page reopens mid-run (reply still streaming on the server)
    if (!convId || !messages.some((m) => m.status === "streaming" || m.status === "pending")) return;
    const t = setInterval(async () => { const r = await fetch(`/api/conversations/${convId}`); if (r.ok) setMessages((await r.json()).messages); }, 2500);
    return () => clearInterval(t);
  }, [convId, messages]);

  const reload = useCallback(async (id: string) => {
    const r = await fetch(`/api/conversations/${id}`);
    if (r.ok) setMessages((await r.json()).messages);
  }, []);

  const run = useCallback(async (prompt: string, requestId: string, retry = false) => {
    if (sending.current) return; sending.current = true;
    setBusy(true); setError(null); setSteps([]); setLive(""); setLiveBlock(null); setHighlight(null);
    let id = convId;
    try {
      if (!id) {
        const r = await fetch("/api/conversations", { method: "POST" });
        if (!r.ok) throw new Error("conv");
        id = (await r.json()).id as string; setConvId(id);
        window.history.replaceState(null, "", `/c/${id}`);
      }
      if (!retry) setMessages((m) => [...m, { id: `local-${requestId}`, role: "user", content: prompt, status: "complete", error_kind: null, data_block: null, value_map: null, followups: [], request_id: requestId, created_at: new Date().toISOString() }]);
      else setMessages((m) => m.filter((x) => !(x.role === "assistant" && x.status === "failed")));
      const res = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ conversationId: id, requestId, text: prompt, retry }) });
      if (res.status === 409) { setError({ kind: "provider", prompt, requestId }); return; }
      if (!res.ok || !res.body) throw new Error(String(res.status));
      for await (const ev of sse(res)) {
        if (ev.type === "step_started") setSteps((s) => [...s, { id: ev.id, label: ev.label, state: "running" }]);
        else if (ev.type === "step_finished") setSteps((s) => s.map((x) => (x.id === ev.id ? { ...x, state: ev.ok ? "ok" : "error", label: ev.label ?? x.label } : x)));
        else if (ev.type === "token") setLive((t) => t + ev.text);
        else if (ev.type === "reset") setLive("");
        else if (ev.type === "data_block") setLiveBlock(ev.block);
        else if (ev.type === "error") setError({ kind: ev.kind, retry_after: ev.retry_after, prompt, requestId });
      }
    } catch {
      setError({ kind: "provider", prompt, requestId });
    } finally {
      sending.current = false; setBusy(false); setLive(""); setSteps([]); setLiveBlock(null);
      if (id) { await reload(id); window.dispatchEvent(new Event("conversations:changed")); router.refresh(); }
    }
  }, [convId, reload, router]);

  const send = (prompt = text) => { const p = prompt.trim(); if (!p || busy) return; setText(""); run(p, uid()); };
  const retryFor = (m: ChatMessage) => { const u = messages.find((x) => x.id === m.reply_to); if (u?.request_id) run(u.content, u.request_id, true); };
  const onChip = (id: string) => setHighlight((h) => ({ id, n: (h?.n ?? 0) + 1 }));
  const empty = !messages.length && !busy;
  const last = messages.at(-1);
  const pendingFail = error && !messages.some((m) => m.status === "failed"); // error shown before reload completes

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-3 py-4 sm:px-4">
          {empty && (
            <div className="py-6">
              <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Ask about the world economy</h1>
              <p className="mt-1 text-sm text-muted">Plain-English questions on World Bank data. You’ll see every tool call and where each number comes from.</p>
              <div className="mt-5 grid gap-3 sm:grid-cols-2">
                {(starters ?? [0, 1, 2, 3].map(() => null)).map((s, i) => s ? (
                  <button key={i} onClick={() => send(s.prompt)} className="rounded-xl border border-border p-3 text-left hover:bg-card">
                    <span className="block text-sm font-medium">{s.prompt}</span>
                    <span className="mt-2 block text-[11px] text-muted">{s.label}</span><Sparkline points={s.spark} />
                  </button>) : <div key={i} className="h-28 animate-pulse rounded-xl bg-card motion-reduce:animate-none" />)}
              </div>
            </div>
          )}
          <ol className="space-y-5" aria-label="Conversation">
            {messages.map((m) => (
              <li key={m.id} className={m.role === "user" ? "flex justify-end" : ""}>
                {m.role === "user" ? <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl bg-mint px-3.5 py-2 text-sm text-black">{m.content}</div>
                  : m.status === "streaming" || m.status === "pending" ? (busy ? null : <p className="text-sm text-muted">Working on it…</p>)
                  : <AssistantMessage m={m} highlight={highlight} onChip={onChip} canAct={!busy && m.id === last?.id}
                      onFollowup={(q) => send(q)} onRetry={() => retryFor(m)} />}
              </li>))}
            {busy && (
              <li className="space-y-3">
                <Steps steps={steps} />
                {liveBlock && <p className="text-xs text-muted">Data loaded: {liveBlock.indicator.label}</p>}
                {live && <RichText text={live} values={{}} onChip={() => {}} streaming />}
              </li>)}
            {pendingFail && !busy && (
              <li><ErrorBox kind={error!.kind} retryAfter={error!.retry_after} onRetry={() => run(error!.prompt, error!.requestId, true)} /></li>)}
          </ol>
          <div ref={bottom} />
        </div>
      </div>
      <form onSubmit={(e) => { e.preventDefault(); send(); }} className="border-t border-border bg-bg px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 sm:px-4">
        <div className="mx-auto flex w-full max-w-3xl items-end gap-2">
          <label htmlFor="composer" className="sr-only">Ask a question</label>
          <textarea id="composer" ref={area} rows={1} value={text} maxLength={1000} placeholder="Ask about GDP, inflation, debt, remittances…"
            onChange={(e) => { setText(e.target.value); e.target.style.height = "auto"; e.target.style.height = Math.min(e.target.scrollHeight, 140) + "px"; }}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
            className="min-h-11 w-full min-w-0 resize-none rounded-xl border border-border bg-bg px-3 py-2.5 text-base placeholder:text-muted sm:text-sm" />
          <Button type="submit" variant="mint" size="icon" className="size-11 shrink-0" disabled={busy || !text.trim()} aria-label="Send"><ArrowUp className="size-5" aria-hidden /></Button>
        </div>
      </form>
    </div>
  );
}
