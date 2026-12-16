import { checkEnv } from "@/lib/env";

export const dynamic = "force-dynamic";

export default function Setup() {
  const { missing } = checkEnv();
  return (
    <main className="mx-auto max-w-xl p-6">
      <h1 className="text-2xl font-bold">Ford &amp; GM Investigator needs setup</h1>
      {missing.length === 0 ? <p className="mt-4">Configuration looks complete. <a className="underline" href="/">Open the app</a>.</p> : (
        <>
          <p className="mt-4 text-muted">These environment variables are missing or still placeholders. Copy <code>.env.example</code> to <code>.env</code>, fill them in, and restart the server.</p>
          <ul className="mt-4 list-disc pl-6 font-mono text-sm">{missing.map((m) => <li key={m}>{m}</li>)}</ul>
          <p className="mt-4 text-sm text-muted">Then apply <code>supabase/migrations/0001_init.sql</code> and run <code>npm run import</code>. See the README.</p>
        </>
      )}
    </main>
  );
}
