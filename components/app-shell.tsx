"use client";
import { FileUp, Library, LogOut, Menu, MessageSquarePlus, PanelLeftClose, PanelLeftOpen, Search, Sparkles, Trash2, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { IngestDialog } from "./investigator/ingest-dialog";
import { ThemeToggle } from "./theme-toggle";
import { Button } from "./ui/button";
import { cn } from "@/lib/utils";

interface Conv { id: string; title: string }

export function AppShell({ children, guest, email }: { children: React.ReactNode; guest: boolean; email: string | null }) {
  const router = useRouter();
  const [convs, setConvs] = useState<Conv[]>([]);
  const [open, setOpen] = useState(false);      // mobile drawer
  const [collapsed, setCollapsed] = useState(false); // desktop
  const [q, setQ] = useState("");
  const [confirm, setConfirm] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [ingest, setIngest] = useState<{ scope: "corpus" | "chat"; conversationId?: string } | null>(null);
  const path = usePathname();
  const refresh = useCallback(async () => {
    const r = await fetch("/api/conversations").then((x) => (x.ok ? x.json() : null)).catch(() => null);
    if (r) setConvs(r.conversations);
  }, []);
  useEffect(() => { refresh(); }, [refresh, path]);
  useEffect(() => { window.addEventListener("conversations:changed", refresh); return () => window.removeEventListener("conversations:changed", refresh); }, [refresh]);
  useEffect(() => setOpen(false), [path]);
  useEffect(() => { const o = (e: Event) => { const d = (e as CustomEvent).detail; setIngest(d?.scope === "chat" ? { scope: "chat", conversationId: d.conversationId } : { scope: "corpus" }); }; window.addEventListener("ingest:open", o); return () => window.removeEventListener("ingest:open", o); }, []);
  useEffect(() => { setCollapsed(localStorage.getItem("sidebar") === "closed"); }, []);
  useEffect(() => { const k = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); (Array.from(document.querySelectorAll<HTMLInputElement>("[data-chat-search]")).find((el) => el.offsetParent !== null))?.focus(); } }; document.addEventListener("keydown", k); return () => document.removeEventListener("keydown", k); }, []);

  const active = path.startsWith("/c/") ? path.slice(3) : null;
  const shown = useMemo(() => convs.filter((c) => c.title.toLowerCase().includes(q.trim().toLowerCase())), [convs, q]);
  const remove = async (id: string) => {
    setDeleting(id);
    const r = await fetch(`/api/conversations/${id}`, { method: "DELETE" }).catch(() => null);
    setDeleting(null); setConfirm(null);
    if (r?.ok) { setConvs((c) => c.filter((x) => x.id !== id)); if (active === id) router.push(`/?new=${Date.now()}`); }
  };

  const nav = "flex min-h-10 items-center gap-2.5 rounded-xl px-3 text-sm text-muted transition-colors hover:bg-mint hover:text-fg";
  const side = (
    <div className="glass flex h-full w-[18rem] flex-col rounded-2xl">
      <div className="flex items-center justify-between p-3 pb-2">
        <span className="flex items-center gap-2 text-base font-bold tracking-tight"><span className="grid size-7 place-items-center rounded-lg bg-accent text-[color:var(--on-accent)]"><Sparkles className="size-4" aria-hidden /></span>Ford &amp; GM Investigator</span>
        <Button variant="ghost" size="icon" className="md:hidden" aria-label="Close menu" onClick={() => setOpen(false)}><X className="size-4" /></Button>
      </div>
      <div className="px-3">
        <label className="relative block"><span className="sr-only">Search conversations</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
          <input data-chat-search value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" className="min-h-10 w-full rounded-xl border border-border bg-bg pl-9 pr-10 text-sm placeholder:text-muted" />
          <kbd className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md bg-mint px-1.5 py-0.5 text-[10px] text-accent">⌘K</kbd>
        </label>
      </div>
      <div className="mt-2 space-y-0.5 px-2">
        <Link href="/" onClick={(e) => { e.preventDefault(); router.push(`/?new=${Date.now()}`); }} className="flex min-h-10 items-center gap-2.5 rounded-xl bg-accent px-3 text-sm font-medium text-[color:var(--on-accent)] shadow-sm transition hover:brightness-110"><MessageSquarePlus className="size-4" aria-hidden />New chat</Link>
        <Link href="/corpus" aria-current={path === "/corpus" ? "page" : undefined} className={cn(nav, path === "/corpus" && "bg-mint text-fg")}><Library className="size-4" aria-hidden />Corpus &amp; coverage</Link>
        <button type="button" onClick={() => setIngest({ scope: "corpus" })} className={cn(nav, "press w-full text-left")} title="Adds the document to the shared corpus: every chat can use it"><FileUp className="size-4" aria-hidden />Add to corpus</button>
      </div>
      <nav aria-label="Recent conversations" className="mt-3 min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        <p className="px-3 pb-1 text-xs font-medium text-muted">Recent</p>
        <ul className="space-y-0.5">
          {shown.map((c) => (
            <li key={c.id} className="group relative">
              {confirm === c.id ? (
                <div className="flex min-h-10 items-center justify-between gap-1 rounded-xl bg-danger-bg px-3 text-xs text-danger-fg" role="alertdialog" aria-label={`Delete ${c.title}?`}>
                  <span className="truncate">Delete this chat?</span>
                  <span className="flex shrink-0 gap-1">
                    <button autoFocus onClick={() => remove(c.id)} disabled={deleting === c.id} className="min-h-8 rounded-lg bg-danger-fg px-2.5 font-medium text-danger-bg">{deleting === c.id ? "…" : "Delete"}</button>
                    <button onClick={() => setConfirm(null)} className="min-h-8 rounded-lg px-2 hover:bg-black/10">Cancel</button>
                  </span>
                </div>
              ) : (<>
                <Link href={`/c/${c.id}`} aria-current={active === c.id ? "page" : undefined}
                  className={cn("block truncate rounded-xl px-3 py-2.5 pr-10 text-sm text-muted transition-colors hover:bg-mint hover:text-fg", active === c.id && "bg-mint font-medium text-fg")}>{c.title}</Link>
                <button onClick={() => setConfirm(c.id)} aria-label={`Delete conversation ${c.title}`} title="Delete chat"
                  className="absolute right-1.5 top-1/2 flex size-8 -translate-y-1/2 items-center justify-center rounded-lg text-muted opacity-0 transition hover:bg-danger-bg hover:text-danger-fg focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"><Trash2 className="size-4" aria-hidden /></button>
              </>)}
            </li>
          ))}
          {!shown.length && <li className="px-3 py-2 text-sm text-muted">{convs.length ? "No matches" : "No conversations yet"}</li>}
        </ul>
      </nav>
      <div className="flex items-center justify-between gap-2 border-t border-border p-3">
        <div className="min-w-0 text-xs text-muted">{guest ? "Guest session" : <span className="block truncate">{email}</span>}</div>
        <div className="flex shrink-0">
          <ThemeToggle />
          <form action="/api/signout" method="post"><Button variant="ghost" size="icon" type="submit" aria-label="Sign out" title="Sign out"><LogOut className="size-4" /></Button></form>
        </div>
      </div>
    </div>
  );
  return (
    <div className="flex h-dvh overflow-hidden p-0 md:p-3 md:gap-0">
      {/* desktop: the width animates; the panel inside keeps its size so text does not reflow */}
      <aside aria-hidden={collapsed} inert={collapsed} className={cn("hidden shrink-0 overflow-hidden transition-[width,margin,opacity] duration-[420ms] ease-[var(--ease-sheet)] motion-reduce:transition-none md:block", collapsed ? "w-0 opacity-0" : "mr-3 w-[18rem] opacity-100")}>{side}</aside>
      {/* mobile: slide-in panel + fading scrim, always mounted so it can animate out */}
      <div className={cn("fixed inset-0 z-40 md:hidden", open ? "" : "pointer-events-none")} aria-hidden={!open} inert={!open}>
        <button aria-label="Close menu" tabIndex={-1} className={cn("absolute inset-0 bg-black/50 transition-opacity duration-300", open ? "opacity-100" : "opacity-0")} onClick={() => setOpen(false)} />
        <div className={cn("relative h-full w-[18rem] max-w-[85vw] p-2 transition-transform duration-[420ms] ease-[var(--ease-sheet)] motion-reduce:transition-none", open ? "translate-x-0" : "-translate-x-full")}>{side}</div>
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-1 px-2 py-1.5 md:px-0">
          <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu" onClick={() => setOpen(true)}><Menu className="size-4" /></Button>
          <Button variant="ghost" size="icon" className="hidden md:inline-flex" aria-label={collapsed ? "Show sidebar" : "Hide sidebar"}
            onClick={() => { setCollapsed(!collapsed); localStorage.setItem("sidebar", collapsed ? "open" : "closed"); }}>
            {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
          </Button>
          {active && <span className="glass max-w-[min(32rem,60vw)] truncate rounded-full px-3 py-1 text-xs text-muted" title={convs.find((c) => c.id === active)?.title}>{convs.find((c) => c.id === active)?.title ?? ""}</span>}
        </div>
        <main className="min-h-0 flex-1">{children}</main>
      </div>
      <IngestDialog open={!!ingest} scope={ingest?.scope ?? "corpus"} conversationId={ingest?.conversationId} onClose={() => setIngest(null)} />
    </div>
  );
}
