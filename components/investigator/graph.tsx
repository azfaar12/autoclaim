"use client";
import { ArrowLeft, Building2, CalendarClock, Car, ChevronDown, Cog, ExternalLink, Factory, FileWarning, Landmark, MapPin, Search, SearchCheck, Tag, Wrench } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { factLines, HEAD, kindPlural, layout, linkLine, ROW, type GraphEntity, type GraphGroup, type GraphHit, type GraphLink } from "@/lib/graph";
import { safeHttps } from "@/lib/investigator";
import { cn } from "@/lib/utils";

const ICON: Record<string, typeof Car> = { company: Building2, brand: Tag, model: Car, plant: Factory, place: MapPin, system: Wrench, recall: FileWarning, investigation: SearchCheck, engine: Cog, event: CalendarClock, rule: Landmark };
const START = [["plant:kentucky-truck", "Kentucky Truck Plant", "plant"], ["model:f-150", "F-150", "model"], ["company:magna", "Magna", "company"], ["system:brakes", "Brakes", "system"], ["recall:25V467000", "Recall 25V467", "recall"], ["place:mexico", "Mexico", "place"]] as const;
const href = (id: string) => `/graph?id=${encodeURIComponent(id)}`;
const api = async <T,>(path: string, signal?: AbortSignal): Promise<T> => {
  const r = await fetch(`/api/inv/graph/${path}`, { signal });
  if (!r.ok) throw new Error(r.status === 404 ? "This item is not in the loaded data." : r.status === 401 ? "The session has ended. Sign in again." : r.status === 503 ? "The connections data is not available right now. Try again in a few minutes." : "The connections could not be loaded.");
  return r.json();
};
const Icon = ({ kind, className }: { kind: string; className?: string }) => { const I = ICON[kind] ?? Tag; return <I className={cn("size-4 shrink-0", className)} aria-hidden />; };

function Finder({ onPick }: { onPick: (id: string) => void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<GraphHit[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [at, setAt] = useState(0);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const w = q.trim();
    if (w.length < 2) { setHits(null); return; }
    const ac = new AbortController();
    const t = setTimeout(() => api<{ items: GraphHit[] }>(`search?q=${encodeURIComponent(w)}`, ac.signal).then((j) => { setHits(j.items); setAt(0); setFailed(false); }).catch(() => !ac.signal.aborted && setFailed(true)), 180);
    return () => { clearTimeout(t); ac.abort(); };
  }, [q]);
  const pick = (h: GraphHit) => { setQ(""); setOpen(false); onPick(h.id); };
  const show = open && q.trim().length > 1 && (hits !== null || failed);
  return (
    <div className="relative w-full sm:max-w-md" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
      <label className="relative block"><span className="sr-only">Find a model, plant, supplier, place, recall or vehicle system</span>
        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
        <input value={q} role="combobox" aria-expanded={show} aria-controls="graph-hits" aria-autocomplete="list" aria-activedescendant={show && hits?.[at] ? `hit-${at}` : undefined}
          onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setOpen(false);
            if (!hits?.length) return;
            if (e.key === "ArrowDown") { e.preventDefault(); setAt((at + 1) % hits.length); }
            if (e.key === "ArrowUp") { e.preventDefault(); setAt((at + hits.length - 1) % hits.length); }
            if (e.key === "Enter" && hits[at]) { e.preventDefault(); pick(hits[at]); }
          }}
          placeholder="Find a model, plant, supplier or recall" className="min-h-11 w-full rounded-xl border border-border bg-card pl-9 pr-3 text-sm placeholder:text-muted" />
      </label>
      {show && (
        <ul id="graph-hits" role="listbox" aria-label="Matches" className="surface absolute inset-x-0 top-full z-20 mt-1.5 max-h-80 overflow-y-auto rounded-xl p-1">
          {failed ? <li className="px-3 py-2 text-sm text-danger-fg">The search could not be run. Try again.</li>
            : !hits!.length ? <li className="px-3 py-2 text-sm text-muted">Nothing matches “{q.trim()}”. Try a model, plant, supplier or recall number.</li>
            : hits!.map((h, i) => (
              <li key={h.id} id={`hit-${i}`} role="option" aria-selected={i === at} onMouseEnter={() => setAt(i)} onMouseDown={(e) => { e.preventDefault(); pick(h); }}
                className={cn("flex cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 text-sm", i === at && "bg-mint")}>
                <Icon kind={h.kind} className="text-accent" /><span className="min-w-0 flex-1"><span className="block truncate font-medium">{h.name}</span><span className="block truncate text-xs text-muted">{h.kind_name}{h.detail ? `: ${h.detail}` : ""}</span></span>
                <span className="shrink-0 text-xs tabular-nums text-muted">{h.links} {h.links === 1 ? "link" : "links"}</span>
              </li>))}
        </ul>)}
    </div>
  );
}

/** The drawing: the thing in the middle, its links on both sides. The list beside it holds the same content, so this is hidden from keyboards and screen readers. */
function Map({ e, chosen, onGroup }: { e: GraphEntity; chosen: string | null; onGroup: (key: string) => void }) {
  const { placed, height } = layout(e.groups);
  const router = useRouter();
  const mid = height / 2, most = Math.max(1, ...e.groups.map((g) => g.count));
  return (
    <div aria-hidden className="relative" style={{ height }}>
      <svg className="absolute inset-0 size-full" viewBox={`0 0 100 ${height}`} preserveAspectRatio="none">
        {placed.map((p) => {
          const y = p.top + HEAD / 2, [a, b] = p.side === "right" ? [58, 65] : [42, 35], m = (a + b) / 2;
          return <path key={p.group.key} d={`M50 ${mid} L${a} ${mid} C${m} ${mid} ${m} ${y} ${b} ${y}`} pathLength={1} fill="none" vectorEffect="non-scaling-stroke" className="fade-in"
            stroke={chosen === p.group.key ? "var(--accent)" : "var(--muted)"} strokeOpacity={chosen === p.group.key ? 1 : 0.45} strokeWidth={1.25 + 3 * (Math.log1p(p.group.count) / Math.log1p(most))} />;
        })}
      </svg>
      <div className="absolute left-1/2 flex w-[24%] -translate-x-1/2 -translate-y-1/2 flex-col items-center gap-1 rounded-2xl bg-accent px-3 py-4 text-center text-[color:var(--on-accent)] shadow-lg" style={{ top: mid }}>
        <Icon kind={e.kind} className="size-6" /><span className="headline text-base font-semibold [overflow-wrap:anywhere]">{e.name}</span><span className="text-xs opacity-80">{e.kind_name}</span>
      </div>
      {placed.map((p) => (
        <div key={p.group.key} className={cn("rise absolute w-[35%]", p.side === "right" ? "left-[65%]" : "left-0 text-right")} style={{ top: p.top }}>
          <button tabIndex={-1} onClick={() => onGroup(p.group.key)} style={{ height: HEAD }}
            className={cn("press flex w-full items-center gap-2 rounded-lg px-2 text-sm font-semibold hover:bg-mint", p.side === "left" && "flex-row-reverse", chosen === p.group.key && "bg-mint text-accent")}>
            <Icon kind={p.group.kind} className="text-accent" /><span className="truncate">{p.group.says}</span><span className="shrink-0 font-normal tabular-nums text-muted">{p.group.count}</span>
          </button>
          {p.group.first.map((x) => (
            <button key={x.id} tabIndex={-1} title={x.name} onClick={() => router.push(href(x.id))} style={{ height: ROW }} className={cn("press block w-full truncate rounded-lg px-8 text-sm hover:bg-mint hover:text-accent", p.side === "right" ? "text-left" : "text-right")}>{x.name}</button>))}
          {p.group.count > p.group.first.length && <button tabIndex={-1} onClick={() => onGroup(p.group.key)} style={{ height: ROW }} className={cn("press block w-full truncate rounded-lg px-8 text-xs text-muted hover:bg-mint", p.side === "right" ? "text-left" : "text-right")}>{p.group.count - p.group.first.length} more in the list</button>}
        </div>))}
    </div>
  );
}

function LinkRow({ x }: { x: GraphLink }) {
  const [open, setOpen] = useState(false);
  const line = linkLine(x), url = safeHttps(x.source.url);
  return (
    <li className="border-t border-border/60 py-1.5 first:border-t-0">
      <div className="flex items-start justify-between gap-2">
        <Link href={href(x.id)} className="min-w-0 flex-1 rounded-lg py-1 text-sm font-medium hover:text-accent">{x.name}{line && <span className="mt-0.5 block text-xs font-normal text-muted">{line}</span>}</Link>
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={`Source for ${x.name}`} className="press flex min-h-8 shrink-0 items-center gap-1 rounded-lg px-2 text-xs text-muted hover:bg-mint hover:text-fg">Source<ChevronDown className={cn("size-3.5 transition-transform duration-300 motion-reduce:transition-none", open && "rotate-180")} aria-hidden /></button>
      </div>
      <div className="fold" data-open={open} aria-hidden={!open} inert={!open}><div>
        <div className="mb-1 rounded-lg bg-mint/50 p-2.5 text-xs">
          {x.quote && <p className="mb-1.5 whitespace-pre-line break-words">“{x.quote.replace(/\s+/g, " ")}”</p>}
          <p className="text-muted">{[x.source.title, x.source.publisher, x.source.published].filter(Boolean).join(", ")}</p>
          {url && <a href={url} target="_blank" rel="noopener noreferrer" className="mt-1 inline-flex min-h-8 items-center gap-1 underline">Open the source<ExternalLink className="size-3.5" aria-hidden /></a>}
        </div>
      </div></div>
    </li>
  );
}

function GroupList({ id, g, open, onToggle }: { id: string; g: GraphGroup; open: boolean; onToggle: () => void }) {
  const [items, setItems] = useState<GraphLink[]>([]);
  const [state, setState] = useState<"idle" | "loading" | "failed">("idle");
  const busy = useRef(false);
  const load = async (page: number) => {
    if (busy.current) return;
    busy.current = true; setState("loading");
    try {
      const j = await api<{ items: GraphLink[] }>(`entities/${id}/links?relation=${encodeURIComponent(g.key)}&page=${page}`);
      setItems((old) => (page === 1 ? j.items : [...old, ...j.items])); setState("idle");
    } catch { setState("failed"); } finally { busy.current = false; }
  };
  useEffect(() => { if (open && !items.length) load(1); }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const next = Math.floor(items.length / 20) + 1;
  return (
    <section>
      <h3><button type="button" onClick={onToggle} aria-expanded={open} className="press flex min-h-11 w-full items-center gap-2.5 rounded-lg px-2 text-left text-sm font-medium hover:bg-mint">
        <Icon kind={g.kind} className="text-accent" /><span className="min-w-0 flex-1">{g.says} <span className="font-normal text-muted">{g.count} {kindPlural(g.kind_name, g.count)}</span></span>
        <ChevronDown className={cn("size-4 text-muted transition-transform duration-300 motion-reduce:transition-none", open && "rotate-180")} aria-hidden /></button></h3>
      {open && (
        <div className="px-2 pb-2" aria-busy={state === "loading"}>
          <ul>{items.map((x) => <LinkRow key={x.link} x={x} />)}</ul>
          {state === "loading" && !items.length && <p className="py-2 text-xs text-muted">Loading links</p>}
          {state === "failed" && <p role="alert" className="py-2 text-xs text-danger-fg">The links could not be loaded. <button type="button" className="underline" onClick={() => load(next)}>Try again</button></p>}
          {state !== "failed" && items.length > 0 && items.length < g.count && <button type="button" disabled={state === "loading"} onClick={() => load(next)} className="press mt-1 min-h-9 w-full rounded-lg border border-border text-xs font-medium text-accent hover:bg-mint disabled:opacity-60">Show {Math.min(20, g.count - items.length)} more</button>}
        </div>)}
    </section>
  );
}

export function GraphView() {
  const router = useRouter();
  const id = useSearchParams().get("id");
  const [e, setE] = useState<GraphEntity | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    setErr(null);
    if (!id) { setE(null); return; }
    const ac = new AbortController();
    api<GraphEntity>(`entities/${id}`, ac.signal).then((x) => { setE(x); setOpen(x.groups.reduce<GraphGroup | null>((a, g) => (!a || g.count > a.count ? g : a), null)?.key ?? null); title.current?.focus({ preventScroll: true }); }).catch((x: Error) => { if (!ac.signal.aborted) { setE(null); setErr(x.message); } });
    return () => ac.abort();
  }, [id, tries]);
  const facts = e ? factLines(e) : [];
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-6xl space-y-5 px-4 py-6 sm:px-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="display text-3xl font-semibold">Connections</h1>
            <p className="mt-1 max-w-prose text-sm text-muted">How Ford&apos;s models, plants, suppliers and recalls are linked. Every link opens its source.</p>
          </div>
          <Finder onPick={(x) => router.push(href(x))} />
        </header>
        {err && <div role="alert" className="text-sm"><p className="text-danger-fg">{err}</p><button type="button" onClick={() => setTries(tries + 1)} className="press mt-3 min-h-9 rounded-full border border-border px-3">Try again</button></div>}
        {!id && (
          <section aria-labelledby="start" className="surface rounded-2xl p-5">
            <h2 id="start" className="headline text-base font-semibold">Start with one of these</h2>
            <ul className="mt-3 flex flex-wrap gap-2">{START.map(([i, name, kind]) => (
              <li key={i}><Link href={href(i)} className="press inline-flex min-h-11 items-center gap-2 rounded-xl border border-border px-4 text-sm font-medium hover:bg-mint"><Icon kind={kind} className="text-accent" />{name}</Link></li>))}</ul>
          </section>)}
        {id && !e && !err && <div className="surface h-96 animate-pulse rounded-2xl motion-reduce:animate-none" aria-busy="true" aria-label="Loading" />}
        {e && (
          <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_23rem]">
            <div className="surface hidden overflow-hidden rounded-2xl p-5 md:block" key={e.id}>
              {e.groups.length ? <Map e={e} chosen={open} onGroup={setOpen} /> : <p className="text-sm text-muted">No links are recorded for this item.</p>}
            </div>
            <section className="surface rounded-2xl p-3" aria-labelledby="thing">
              <div className="px-2 pb-2 pt-1">
                <button type="button" onClick={() => router.back()} className="press -ml-2 mb-1 inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2 text-xs text-muted hover:bg-mint hover:text-fg"><ArrowLeft className="size-3.5" aria-hidden />Back</button>
                <h2 id="thing" ref={title} tabIndex={-1} className="headline text-xl font-semibold !outline-none [overflow-wrap:anywhere]">{e.name}</h2>
                <p className="text-xs text-muted">{e.kind_name}</p>
                {facts.length > 0 && <dl className="mt-3 space-y-2 text-sm">{facts.map(([k, v]) => <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className="break-words">{v}</dd></div>)}</dl>}
              </div>
              {e.groups.map((g) => <GroupList key={e.id + g.key} id={e.id} g={g} open={open === g.key} onToggle={() => setOpen(open === g.key ? null : g.key)} />)}
            </section>
          </div>)}
      </div>
    </div>
  );
}
