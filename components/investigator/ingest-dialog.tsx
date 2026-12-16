"use client";
import { CheckCircle2, FileUp, Loader2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "../ui/button";

const KINDS = [["sales_release", "Sales / deliveries release"], ["filing", "Filing or earnings release"], ["recall_notice", "Recall or dealer notice"], ["other", "Other document"]] as const;
type Result = { status: string; file?: string; message?: string; counts?: Record<string, number> };

export function IngestDialog({ open, onClose, scope = "corpus", conversationId }: { open: boolean; onClose: () => void; scope?: "corpus" | "chat"; conversationId?: string }) {
  const [shown, setShown] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [company, setCompany] = useState("ford");
  const [kind, setKind] = useState("sales_release");
  const [period, setPeriod] = useState("");
  const [date, setDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [res, setRes] = useState<Result | null>(null);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) { setMounted(true); const t = requestAnimationFrame(() => requestAnimationFrame(() => { setShown(true); panel.current?.focus(); })); return () => cancelAnimationFrame(t); }
    setShown(false); const t = setTimeout(() => setMounted(false), 320); return () => clearTimeout(t);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy) onClose(); };
    document.addEventListener("keydown", k); return () => document.removeEventListener("keydown", k);
  }, [open, busy, onClose]);
  useEffect(() => { if (!open) { setFile(null); setErr(null); setRes(null); setPeriod(""); setDate(""); } }, [open]);

  const pick = (f: File | undefined | null) => { setErr(null); setRes(null); if (!f) return; if (!/\.(pdf|html?)$/i.test(f.name)) { setErr("Only PDF and HTML documents can be added."); return; } if (f.size > 25 * 1024 * 1024) { setErr("The file is larger than 25 MB."); return; } setFile(f); };
  const submit = async () => {
    if (!file || busy) return;
    setBusy(true); setErr(null); setRes(null);
    const fd = new FormData();
    fd.set("file", file); fd.set("company", company); fd.set("doc_kind", kind);
    if (scope === "chat" && conversationId) fd.set("conversation_id", conversationId);
    if (period.trim()) fd.set("reporting_period", period.trim()); if (date) fd.set("publication_date", date);
    try {
      const r = await fetch("/api/inv/documents", { method: "POST", body: fd });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) setErr(typeof j.detail === "string" ? j.detail : r.status === 422 ? "The upload was incomplete or malformed. Please try again." : `The document could not be added (error ${r.status}).`); else {
        setRes(j);
        let cur: Result = j;                                    // the server imports in the background; poll until it says imported/failed
        for (let i = 0; i < 300 && cur.status === "processing"; i++) {
          await new Promise((ok) => setTimeout(ok, 2000));
          const sr = await fetch(`/api/inv/corpus/documents/status?file=${encodeURIComponent(j.file)}`).then((x) => (x.ok ? x.json() : null)).catch(() => null);
          if (sr) { cur = sr; setRes(sr); }
        }
        if (cur.status === "failed" || cur.status === "unknown") { setErr(cur.message ?? "The import did not finish."); setRes(null); }
        window.dispatchEvent(new Event(scope === "chat" ? "docs:changed" : "corpus:changed"));
      }
    } catch { setErr("The document could not be uploaded. Is the backend running?"); } finally { setBusy(false); }
  };
  if (!mounted) return null;
  const field = "mt-1 min-h-10 w-full rounded-lg border border-border bg-bg px-3 text-sm";
  return (
    <div className={`fixed inset-0 z-50 flex items-center justify-center p-4 transition-opacity duration-300 ${shown ? "opacity-100" : "pointer-events-none opacity-0"}`} role="presentation">
      <button aria-label="Close" tabIndex={-1} className="absolute inset-0 bg-black/45 backdrop-blur-[2px]" onClick={() => !busy && onClose()} />
      <div ref={panel} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="ing-title" className={`surface relative w-full max-w-lg rounded-2xl p-5 outline-none transition-all duration-[380ms] ease-[var(--ease-sheet)] ${shown ? "translate-y-0 scale-100" : "translate-y-3 scale-95"}`}>
        <div className="flex items-start justify-between gap-3">
          <div><h2 id="ing-title" className="headline text-lg font-semibold">{scope === "chat" ? "Attach a document to this chat" : "Add a document to the shared corpus"}</h2><p className="mt-0.5 text-xs text-muted">{scope === "chat" ? "Only this chat can read and cite it. Other chats and the shared corpus are not affected, and it is removed if you delete the chat." : "Every chat can search and cite it. The file is hash-pinned; the choices below are recorded as yours, not as facts from the document."}</p></div>
          <button onClick={onClose} disabled={busy} aria-label="Close" className="flex size-9 shrink-0 items-center justify-center rounded-lg hover:bg-mint"><X className="size-4" aria-hidden /></button>
        </div>
        <div onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files?.[0]); }}
          className={`mt-4 flex flex-col items-center gap-1 rounded-xl border border-dashed px-4 py-6 text-center transition-colors ${drag ? "border-accent bg-mint" : "border-border"}`}>
          <FileUp className="size-6 text-accent" aria-hidden />
          {file ? <p className="break-all text-sm font-medium">{file.name} <span className="font-normal text-muted">({(file.size / 1024).toFixed(0)} KB)</span></p> : <p className="text-sm">Drop a PDF or HTML file here</p>}
          <Button type="button" variant="outline" size="sm" onClick={() => input.current?.click()}>{file ? "Choose a different file" : "Choose file"}</Button>
          <input ref={input} type="file" accept=".pdf,.html,.htm,application/pdf,text/html" className="sr-only" aria-label="Document file" onChange={(e) => pick(e.target.files?.[0])} />
        </div>
        <div className="mt-3 grid grid-cols-2 gap-3 text-xs">
          <label>Company<select className={field} value={company} onChange={(e) => setCompany(e.target.value)}><option value="ford">Ford</option><option value="gm">GM</option><option value="other">Other / both</option></select></label>
          <label>Document type<select className={field} value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          <label>Period (optional)<input className={field} placeholder="2024Q3 or 2024-05" value={period} onChange={(e) => setPeriod(e.target.value)} maxLength={7} /></label>
          <label>Published on (optional)<input className={field} type="date" value={date} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setDate(e.target.value)} /></label>
        </div>
        <p className="mt-2 text-[11px] text-muted">Without a date, the app uses a date printed in the document, then the PDF&rsquo;s metadata. Answers that use an &ldquo;as of&rdquo; cutoff only see documents whose date is known.</p>
        <div aria-live="polite">
          {err && <p role="alert" className="mt-3 rounded-lg bg-danger-bg p-2 text-sm text-danger-fg">{err}</p>}
          {res && <p className={`mt-3 flex items-start gap-2 rounded-lg p-2 text-sm ${res.status === "processing" ? "bg-mint text-fg" : "bg-verified-bg text-verified-fg"}`}>{res.status === "processing" ? <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden /> : <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden />}<span>{res.message ?? res.status}{res.file ? ` (${res.file})` : ""}{res.counts?.passages ? ` — ${res.counts.passages} searchable passages.` : ""}</span></p>}
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>{res?.status === "imported" ? "Done" : "Close"}</Button>
          <Button variant="mint" onClick={submit} disabled={!file || busy || !!res}>{busy ? <><Loader2 className="size-4 animate-spin" aria-hidden />Importing…</> : scope === "chat" ? "Attach to chat" : "Add to corpus"}</Button>
        </div>
      </div>
    </div>
  );
}
