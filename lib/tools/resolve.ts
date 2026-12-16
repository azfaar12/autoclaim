import { z } from "zod";
import { COUNTRY_ALIASES, CUSTOM_GROUPS, norm } from "../aliases";
import type { RunContext } from "./context";
import type { Country, CountryGroup } from "../types";

export const MAX_COUNTRIES = 12;
export const resolveSchema = z.object({ names: z.array(z.string().min(1).max(80)).min(1).max(30) });

function lev(a: string, b: string) {
  const dp = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
  for (let j = 1; j <= b.length; j++) dp[0][j] = j;
  for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++)
    dp[i][j] = Math.min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
  return dp[a.length][b.length];
}

export function buildIndex(countries: Country[], groups: CountryGroup[]) {
  const c = new Map<string, string>();
  for (const k of countries) {
    for (const key of [k.name, k.iso3, k.iso2 ?? "", ...(k.aliases ?? []), ...(COUNTRY_ALIASES[k.iso3] ?? []), k.name.split(",")[0]]) {
      const n = norm(key); if (n && !c.has(n)) c.set(n, k.iso3);
    }
  }
  const have = new Set(countries.map((k) => k.iso3));
  const g = new Map<string, CountryGroup>();
  const all = groups.filter((x) => !CUSTOM_GROUPS.some((cg) => norm(cg.name) === norm(x.name)));
  for (const cg of CUSTOM_GROUPS)
    all.push({ name: cg.name, kind: "custom", aliases: cg.aliases, members: cg.members.filter((m) => have.has(m)) });
  for (const x of all) for (const key of [x.name, ...x.aliases]) g.set(norm(key), x);
  return { c, g, countries };
}

export async function resolveCountries(ctx: RunContext, input: z.infer<typeof resolveSchema>) {
  const { c, g, countries } = buildIndex(await ctx.store.listCountries(), await ctx.store.listGroups());
  const byIso = new Map(countries.map((k) => [k.iso3, k]));
  const resolved: { input: string; iso3: string; name: string }[] = [];
  const groups: { input: string; group: string; kind: string; members: string[] }[] = [];
  const unresolved: { input: string; suggestions: string[] }[] = [];
  const set = new Set<string>();
  for (const name of input.names) {
    const n = norm(name);
    const grp = g.get(n) ?? g.get(n.replace(/ countries$/, "")) ?? g.get(n.replace(/^the /, ""));
    const iso = c.get(n) ?? c.get(n.replace(/^the /, ""));
    if (iso) {
      resolved.push({ input: name, iso3: iso, name: byIso.get(iso)!.name }); set.add(iso);
    } else if (grp && grp.members.length) {
      groups.push({ input: name, group: grp.name, kind: grp.kind, members: grp.members });
      grp.members.forEach((m) => set.add(m));
    } else {
      const cand = [...c.keys()].map((k) => ({ k, d: k.includes(n) || n.includes(k) ? 0 : lev(n, k) })).filter((x) => x.d <= Math.max(2, Math.floor(n.length / 4)))
        .sort((a, b) => a.d - b.d);
      const sug = [...new Set(cand.map((x) => byIso.get(c.get(x.k)!)!.name))].slice(0, 3);
      unresolved.push({ input: name, suggestions: sug });
    }
  }
  const iso3 = [...set];
  const out: Record<string, unknown> = { iso3, resolved: resolved.length ? resolved : undefined, groups: groups.map((x) => ({ group: x.group, n: x.members.length })), unresolved: unresolved.length ? unresolved : undefined };
  if (iso3.length > MAX_COUNTRIES) {
    out.error = "too_many_countries";
    out.guidance = `${iso3.length} countries is over the limit of ${MAX_COUNTRIES} per request. Ask the user to narrow it (for example a smaller group such as G7 or a region, or a short list of countries) or offer a clickable suggestion.`;
  }
  if (!iso3.length && unresolved.length) out.guidance = "Nothing resolved. Tell the user which countries and groups are supported and offer a nearby question.";
  return out;
}
