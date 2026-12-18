"use client";
import { ExternalLink, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { safeHttps, type InvEvidence } from "@/lib/investigator";

interface Cell { row_idx: number; row_label: string; col_name: string; raw: string | null; status: string; bbox: number[] | null }
interface Tbl { page: number; title: string; review_status: string; cells: Cell[] }

function parse(locator: string) {
  const sales = /^p(\d+)\/r(\d+)\/(\w+)$/.exec(locator);
  if (sales) return { kind: "cell" as const, page: +sales[1], row: +sales[2], col: sales[3] };
  const page = /^p(\d+)$/.exec(locator);
  if (page) return { kind: "page" as const, page: +page[1] };
  const block = /^b(\d+)$/.exec(locator);
  if (block) return { kind: "block" as const, n: +block[1] };
  return { kind: "other" as const };
}

export function EvidenceDrawer({ ev, onClose: onCloseNow }: { ev: InvEvidence; onClose: () => void }) {
  const [shown, setShown] = useState(false);
  useEffect(() => { const t = requestAnimationFrame(() => requestAnimationFrame(() => setShown(true))); return () => cancelAnimationFrame(t); }, []);
  const closing = useRef(false);
  const onClose = useCallback(() => { if (closing.current) return; closing.current = true; setShown(false); setTimeout(onCloseNow, 300); }, [onCloseNow]);
  const ref = useRef<HTMLDivElement>(null);
  const loc = parse(ev.locator);
  const [table, setTable] = useState<Tbl | null>(null);
  const [passage, setPassage] = useState<{ passage: { section: string | null; text: string; page: number | null }; context: { locator: string; text: string }[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); prev?.focus(); };
  }, [onClose]);

  useEffect(() => {
    setTable(null); setPassage(null); setErr(null);
    if (!ev.source_id) return;
    const ac = new AbortController();
    if (loc.kind === "cell") {
      fetch(`/api/inv/sources/${ev.source_id}/table`, { signal: ac.signal }).then((r) => (r.ok ? r.json() : Promise.reject())).then((j) => setTable((j.tables as Tbl[]).find((t) => t.page === loc.page) ?? null)).catch(() => !ac.signal.aborted && setErr("Could not load the extracted table."));
    } else if (loc.kind === "block") {
      fetch(`/api/inv/sources/${ev.source_id}/passage?locator=${encodeURIComponent(ev.locator)}&context=1`, { signal: ac.signal }).then((r) => (r.ok ? r.json() : Promise.reject())).then(setPassage).catch(() => !ac.signal.aborted && setErr("Could not load the passage."));
    }
    return () => ac.abort();
  }, [ev.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const rowCells = loc.kind === "cell" && table ? table.cells.filter((c) => c.row_idx === loc.row) : [];
  const target = loc.kind === "cell" ? rowCells.find((c) => c.col_name === loc.col) : undefined;
  const bbox = target?.bbox ? `&bbox=${target.bbox.map((n) => n.toFixed(1)).join(",")}` : "";
  const page = loc.kind === "cell" || loc.kind === "page" ? loc.page : null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="presentation">
      <button aria-label="Close evidence" className={`absolute inset-0 bg-black/45 backdrop-blur-[2px] transition-opacity duration-300 ${shown ? "opacity-100" : "opacity-0"}`} onClick={onClose} tabIndex={-1} />
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="ev-title" className={`relative flex h-full w-full max-w-xl flex-col overflow-y-auto border-l border-border bg-card p-4 shadow-2xl outline-none [@media(prefers-reduced-motion:reduce)]:transition-opacity transition-transform duration-[420ms] ease-[var(--ease-sheet)] motion-reduce:transition-none ${shown ? "translate-x-0" : "translate-x-full"}`}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 id="ev-title" className="break-words text-base font-semibold">{ev.source_file}</h2>
            <p className="text-xs text-muted">{[ev.doc_type, ev.publication_date && `published ${ev.publication_date}${ev.publication_provenance ? ` (${ev.publication_provenance.replace("_", " ")})` : ""}`, ev.accession && `accession ${ev.accession}`].filter(Boolean).join(" · ") || "Publication date unknown"}</p>
          </div>
          <button onClick={onClose} aria-label="Close" className="flex size-10 shrink-0 items-center justify-center rounded-lg hover:bg-card"><X className="size-4" aria-hidden /></button>
        </div>
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
          <dt className="text-muted">Locator</dt><dd className="break-all font-mono">{ev.locator}</dd>
          <dt className="text-muted">Version</dt><dd className="break-all font-mono">{ev.source_version}</dd>
        </dl>
        {loc.kind === "cell" && (
          <section className="mt-4" aria-label="Extracted row">
            <h3 className="text-sm font-medium">Extracted row{target ? ` — ${target.row_label}` : ""}</h3>
            {err && <p role="alert" className="mt-1 text-sm text-danger-fg">{err}</p>}
            {table && (
              <div className="scroll-x mt-1"><table className="w-full text-xs">
                <thead><tr className="text-left text-muted"><th className="py-1 pr-3 font-medium">Column</th><th className="py-1 pr-3 font-medium">As printed</th><th className="py-1 font-medium">Status</th></tr></thead>
                <tbody>{rowCells.map((c) => (
                  <tr key={c.col_name} className={c.col_name === loc.col ? "bg-mint/40 font-medium" : ""}>
                    <td className="py-1 pr-3 font-mono">{c.col_name}</td><td className="py-1 pr-3">{c.raw}</td><td className="py-1">{c.status.replace("_", " ")}</td>
                  </tr>))}</tbody>
              </table></div>)}
            {table && <p className="mt-1 text-xs text-muted">Table review status: {table.review_status}. Zero, “-” (none reported) and “N/A” are kept distinct.</p>}
          </section>)}
        {passage && (
          <section className="mt-4" aria-label="Passage">
            <h3 className="text-sm font-medium">{passage.passage.section ?? "Passage"}</h3>
            {passage.context.map((c) => (
              <p key={c.locator} className={`mt-2 whitespace-pre-wrap break-words rounded-lg p-2 text-sm ${c.locator === ev.locator ? "bg-mint/40" : "text-muted"}`}>{c.text}</p>))}
          </section>)}
        {!passage && ev.excerpt && loc.kind !== "cell" && (
          <section className="mt-4"><h3 className="text-sm font-medium">Excerpt</h3><p className="mt-1 whitespace-pre-wrap break-words rounded-lg bg-card p-2 text-sm">{ev.excerpt}</p></section>)}
        {ev.source_id && page && (
          <section className="mt-4" aria-label="Original page">
            <h3 className="text-sm font-medium">Original page {page}</h3>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={`/api/inv/sources/${ev.source_id}/page/${page}.png?${bbox.slice(1)}`} alt={`Rendered page ${page} of ${ev.source_file}${target ? `, with the ${target.row_label} ${target.col_name} cell highlighted` : ""}`} className="mt-1 w-full rounded-lg border border-border" loading="lazy" />
          </section>)}
        <div className="mt-4 flex flex-wrap gap-3 pb-4 text-sm">
          {ev.source_id && <a className="inline-flex min-h-10 items-center gap-1 underline" href={`/api/inv/sources/${ev.source_id}/file`} target="_blank" rel="noopener noreferrer">Open source document<ExternalLink className="size-3.5" aria-hidden /></a>}
          {safeHttps(ev.publisher_url) && <a className="inline-flex min-h-10 items-center gap-1 underline" href={safeHttps(ev.publisher_url)} target="_blank" rel="noopener noreferrer">Publisher page<ExternalLink className="size-3.5" aria-hidden /></a>}
        </div>
      </div>
    </div>
  );
}
