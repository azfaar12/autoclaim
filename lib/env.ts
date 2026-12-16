export interface EnvStatus { ok: boolean; missing: string[] }

/** Required for the web app. SUPABASE_SERVICE_ROLE_KEY is only needed by the import script. */
export function checkEnv(): EnvStatus {
  const need: [string, string | undefined][] = [
    ["NEXT_PUBLIC_SUPABASE_URL", process.env.NEXT_PUBLIC_SUPABASE_URL],
    ["NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY],
    ["GROQ_API", process.env.GROQ_API],
  ];
  const missing = need.filter(([, v]) => !v || /YOUR-PROJECT|xxx/.test(v)).map(([k]) => k);
  return { ok: missing.length === 0, missing };
}
export const usageLimit = () => Math.max(1, Number(process.env.USAGE_LIMIT_PER_HOUR) || 30);
