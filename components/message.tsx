"use client";
import { AlertTriangle, CheckCircle2, ChevronRight, Loader2, RotateCcw, XCircle } from "lucide-react";
import { useEffect, useRef } from "react";
import { ERROR_TEXT } from "@/lib/agent/errors";
import type { ChatMessage, DataBlock, ErrorKind, ToolTrace, ValueMap } from "@/lib/types";
import { cn } from "@/lib/utils";
import { DataBlockView } from "./data-block";
import { Button } from "./ui/button";

export type Highlight = { id: string; n: number } | null;
export interface LiveStep { id: string; label: string; state: "running" | "ok" | "error" }

function Chip({ id, values, onClick }: { id: string; values: ValueMap; onClick: (id: string) => void }) {
  const v = values[id];
  if (!v) return <span className="rounded bg-card px-1 text-muted">…</span>;
  return (
    <button type="button" onClick={() => onClick(id)} title={`Verified: ${v.label}. Click to see the row and tool call.`}
      className="mx-0.5 inline-flex items-center gap-1 rounded-md border border-verified-bd bg-verified-bg px-1.5 py-0.5 align-baseline text-[0.92em] font-semibold text-verified-fg hover:brightness-95">
      <CheckCircle2 className="size-3" aria-hidden /><span className="sr-only">verified </span>{v.display}
    </button>
  );
}

function Inline({ text, values, onChip }: { text: string; values: ValueMap; onChip: (id: string) => void }) {
  const out: React.ReactNode[] = [];
  const re = /\{\{v:([\w-]+)\}\}|\*\*(.+?)\*\*/g;
  let last = 0, m: RegExpExecArray | null, k = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(m[1] ? <Chip key={k++} id={m[1]} values={values} onClick={onChip} /> : <strong key={k++}><Inline text={m[2]} values={values} onChip={onChip} /></strong>);
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

export function RichText({ text, values, onChip, streaming }: { text: string; values: ValueMap; onChip: (id: string) => void; streaming?: boolean }) {
  const clean = streaming ? text.replace(/\{\{[^}]*$/, "").replace(/\n?\s*\**FOLLOW-?UPS?:?[\s\S]*$/i, "") : text;
  const lines = clean.split("\n");
  const blocks: React.ReactNode[] = [];
  const cells = (l: string) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*\|/.test(line)) { // markdown table
      const rows: string[][] = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) { if (!/^\s*\|[\s:|-]+\|?\s*$/.test(lines[i])) rows.push(cells(lines[i])); i++; }
      i--;
      const [head, ...body] = rows;
      blocks.push(
        <div key={blocks.length} className="scroll-x" tabIndex={0} role="region" aria-label="Table">
          <table className="w-full min-w-max border-collapse text-sm">
            <thead><tr className="border-b border-border text-left text-xs text-muted">{head.map((c, j) => <th key={j} scope="col" className="py-1 pr-4 font-medium"><Inline text={c} values={values} onChip={onChip} /></th>)}</tr></thead>
            <tbody>{body.map((r, j) => <tr key={j} className="border-b border-border/60">{r.map((c, k) => <td key={k} className="py-1.5 pr-4"><Inline text={c} values={values} onChip={onChip} /></td>)}</tr>)}</tbody>
          </table>
        </div>);
    } else if (line.trim()) blocks.push(<p key={blocks.length}><Inline text={line} values={values} onChip={onChip} /></p>);
  }
  return <div className="space-y-2 leading-relaxed">{blocks}</div>;
}

export function Trace({ runs, activeCall }: { runs: ToolTrace[]; activeCall: { seq: number; n: number } | null }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (!activeCall) return;
    const d = ref.current; if (!d) return;
    d.open = true;
    const el = d.querySelector<HTMLElement>(`[data-seq="${activeCall.seq}"]`);
    if (el) { el.scrollIntoView({ block: "nearest", behavior: "smooth" }); el.classList.remove("hl"); void el.offsetWidth; el.classList.add("hl"); }
  }, [activeCall]);
  if (!runs.length) return null;
  return (
    <details ref={ref} className="group mt-3 rounded-xl border border-border">
      <summary className="flex min-h-10 cursor-pointer list-none items-center gap-1.5 px-3 text-sm font-medium"><ChevronRight className="size-4 transition-transform group-open:rotate-90" aria-hidden />Tool-call trace <span className="text-muted">({runs.length} {runs.length === 1 ? "call" : "calls"})</span></summary>
      <ol className="space-y-2 border-t border-border p-3">
        {runs.map((r) => (
          <li key={r.seq} data-seq={r.seq} className="rounded-lg bg-card p-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-2"><span className="font-mono text-[13px] font-semibold">{r.seq}. {r.tool_name}</span>
              <span className={cn("rounded px-1.5 py-0.5 font-medium", r.status === "ok" ? "bg-verified-bg text-verified-fg" : "bg-danger-bg text-danger-fg")}>{r.status}</span>
              <span className="text-muted">{r.duration_ms} ms</span></div>
            <pre className="scroll-x mt-1.5 whitespace-pre-wrap break-words font-mono text-[11px] text-muted">{JSON.stringify(r.args)}</pre>
            <p className="mt-1 break-words">{summarize(r)}</p>
          </li>))}
      </ol>
    </details>
  );
}
function summarize(r: ToolTrace) {
  const m = r.result_meta as any;
  if (r.status === "error") return `Error: ${m.message ?? m.error ?? "failed"}`;
  switch (r.tool_name) {
    case "resolve_countries": return `Resolved ${m.resolved?.length ?? 0} countries${m.groups?.length ? ` from ${m.groups.join(", ")}` : ""}${m.unresolved?.length ? `; unresolved: ${m.unresolved.join(", ")}` : ""}: ${m.resolved?.join(", ")}`;
    case "search_indicators": return m.matches?.length ? `Matches: ${m.matches.join(", ")}` : "No match";
    case "get_indicator_data": return `${m.rows} observations for ${m.countries?.length} countries as ${m.dataset_ref}${m.notes?.length ? `. ${m.notes.join(" ")}` : ""}`;
    case "analyze": return `${m.operation}: ${m.rows} rows, years ${Array.isArray(m.years_used) ? (m.years_used.length > 1 ? `${m.years_used[0]}–${m.years_used.at(-1)}` : m.years_used[0]) : m.years_used}${m.unavailable?.length ? `; unavailable: ${m.unavailable.join("; ")}` : ""}`;
    default: return JSON.stringify(m);
  }
}

export function Steps({ steps }: { steps: LiveStep[] }) {
  return (
    <ol aria-live="polite" aria-label="Agent progress" className="space-y-1.5 rounded-xl border border-border bg-card p-3 text-sm">
      {steps.map((s) => (
        <li key={s.id} className="flex items-center gap-2">
          {s.state === "running" ? <Loader2 className="size-4 animate-spin text-muted motion-reduce:animate-none" aria-label="running" /> : s.state === "ok" ? <CheckCircle2 className="size-4 text-verified-fg" aria-label="done" /> : <XCircle className="size-4 text-danger-fg" aria-label="failed" />}
          <span className={s.state === "running" ? "" : "text-muted"}>{s.label}</span>
        </li>))}
      {!steps.length && <li className="flex items-center gap-2 text-muted"><Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />Thinking…</li>}
    </ol>
  );
}

export function ErrorBox({ kind, retryAfter, onRetry }: { kind: ErrorKind; retryAfter?: number; onRetry?: () => void }) {
  const wait = retryAfter ? ` (about ${retryAfter >= 90 ? `${Math.ceil(retryAfter / 60)} min` : `${retryAfter}s`})` : "";
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl bg-danger-bg p-3 text-sm text-danger-fg">
      <AlertTriangle className="size-4 shrink-0" aria-hidden /><span className="min-w-0 flex-1">{ERROR_TEXT[kind]}{kind === "rate_limit" || kind === "usage_limit" ? wait : ""}</span>
      {onRetry && kind !== "validation" && <Button size="sm" variant="outline" className="bg-bg text-fg" onClick={onRetry}><RotateCcw className="size-3.5" aria-hidden />Retry</Button>}
    </div>
  );
}

export function AssistantMessage({ m, highlight, onChip, onFollowup, onRetry, canAct }: {
  m: ChatMessage; highlight: Highlight; onChip: (id: string) => void; onFollowup: (q: string) => void; onRetry: () => void; canAct: boolean;
}) {
  const values = m.value_map ?? {};
  const call = highlight && values[highlight.id] ? { seq: values[highlight.id].call, n: highlight.n } : null;
  if (m.status === "failed") return <ErrorBox kind={m.error_kind ?? "provider"} retryAfter={m.error_detail?.retry_after} onRetry={canAct ? onRetry : undefined} />;
  return (
    <div>
      <RichText text={m.content} values={values} onChip={onChip} />
      {m.data_block && <DataBlockView block={m.data_block as DataBlock} values={values} highlight={highlight} />}
      <Trace runs={m.tool_runs ?? []} activeCall={call} />
      {m.followups.length > 0 && canAct && (
        <div className="mt-3 flex flex-wrap gap-2" aria-label="Suggested follow-ups">
          {m.followups.map((f) => <button key={f} onClick={() => onFollowup(f)} className="min-h-9 rounded-full border border-border px-3 text-left text-xs hover:bg-card">{f}</button>)}
        </div>)}
    </div>
  );
}
