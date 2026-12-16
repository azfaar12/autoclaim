"use client";
import { Check, Loader2, TriangleAlert } from "lucide-react";

export interface Step { key: string; text: string; state: "running" | "ok" | "partial" }

/** What the assistant is doing, in plain words. One quiet card: a small orb, the current step, and the steps already done. */
export function Progress({ steps }: { steps: Step[] }) {
  const current = [...steps].reverse().find((s) => s.state === "running") ?? steps.at(-1);
  return (
    <div role="status" aria-live="polite" className="surface relative overflow-hidden rounded-2xl p-4">
      <span className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-accent to-transparent opacity-70" aria-hidden />
      <div className="flex items-center gap-3">
        <span className="orb orb-sm shrink-0" aria-hidden />
        <div className="min-w-0">
          <p className="headline text-sm font-semibold">Looking into it</p>
          <p key={current?.key} className="rise truncate text-sm shimmer" >{current?.text ?? "Reading your question"}</p>
        </div>
      </div>
      {steps.length > 1 && (
        <ul className="mt-3 space-y-1.5 border-t border-border pt-3 text-xs">
          {steps.map((s) => (
            <li key={s.key} className={`flex items-center gap-2 transition-colors ${s.state === "running" ? "text-fg" : "text-muted"}`}>
              {s.state === "running" ? <Loader2 className="size-3.5 animate-spin text-accent motion-reduce:animate-none" aria-hidden />
                : s.state === "ok" ? <Check className="size-3.5 text-verified-fg" aria-hidden /> : <TriangleAlert className="size-3.5 text-danger-fg" aria-hidden />}
              <span className="break-words">{s.text}</span>
            </li>))}
        </ul>)}
    </div>
  );
}
