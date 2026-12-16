"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ThemeToggle } from "@/components/theme-toggle";
import { browserClient } from "@/lib/supabase/client";

export default function Login() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent" | "guest">("idle");
  const [err, setErr] = useState("");

  async function magic(e: React.FormEvent) {
    e.preventDefault(); setErr(""); setState("sending");
    const { error } = await browserClient().auth.signInWithOtp({ email, options: { emailRedirectTo: `${location.origin}/auth/callback` } });
    if (error) { setErr("Could not send the link. Check the address and try again."); setState("idle"); } else setState("sent");
  }
  async function guest() {
    setErr(""); setState("guest");
    const sb = browserClient();
    const { error } = await sb.auth.signInAnonymously();
    if (error) { setErr("Guest sign-in is unavailable. Enable anonymous sign-ins in Supabase, or use the email link."); setState("idle"); return; }
    const res = await fetch("/api/guest", { method: "POST" });
    const { id } = await res.json().catch(() => ({ id: null }));
    router.replace(id ? `/c/${id}` : "/");
    router.refresh();
  }
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <div className="absolute right-3 top-3"><ThemeToggle /></div>
      <div className="w-full max-w-sm">
        <div className="rounded-2xl bg-mint p-6 text-fg">
          <h1 className="text-3xl font-bold tracking-tight">Ford &amp; GM Investigator</h1>
          <p className="mt-2 text-sm">Investigate Ford and GM U.S. sales, recalls and earnings. Every number links back to the source page it came from.</p>
        </div>
        <div className="mt-6 space-y-4">
          <Button className="w-full" variant="mint" onClick={guest} disabled={state === "guest"}>{state === "guest" ? "Setting up…" : "Try as guest"}</Button>
          <p className="text-center text-xs text-muted">or sign in with an email link</p>
          {state === "sent" ? <p role="status" className="rounded-lg border border-border p-3 text-sm">Check your inbox for the sign-in link.</p> : (
            <form onSubmit={magic} className="space-y-3">
              <label className="sr-only" htmlFor="email">Email</label>
              <Input id="email" type="email" required placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
              <Button type="submit" variant="outline" className="w-full" disabled={state === "sending"}>{state === "sending" ? "Sending…" : "Email me a link"}</Button>
            </form>
          )}
          {err && <p role="alert" className="text-sm text-danger-fg">{err}</p>}
        </div>
      </div>
    </main>
  );
}
