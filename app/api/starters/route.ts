import { serverClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

const STARTERS = [
  { prompt: "How did South Asia recover after COVID?", label: "GDP growth, India", code: "NY.GDP.MKTP.KD.ZG", iso3: ["IND", "BGD", "NPL"] },
  { prompt: "Which G7 country has the highest debt to GDP?", label: "Government debt, Japan", code: "GC.DOD.TOTL.GD.ZS", iso3: ["JPN", "ITA", "USA", "GBR"] },
  { prompt: "Compare inflation in Pakistan, India and Bangladesh since 2015", label: "Inflation, Pakistan", code: "FP.CPI.TOTL.ZG", iso3: ["PAK"] },
  { prompt: "Do remittances matter more for Nepal or the Philippines?", label: "Remittances, Nepal", code: "BX.TRF.PWKR.DT.GD.ZS", iso3: ["NPL", "PHL"] },
];
let cache: { at: number; data: unknown } | null = null;

export async function GET() {
  if (cache && Date.now() - cache.at < 10 * 60_000) return Response.json(cache.data);
  const db = await serverClient();
  const out = await Promise.all(STARTERS.map(async (s) => {
    const { data } = await db.from("observations").select("iso3,year,value").eq("indicator_code", s.code).in("iso3", s.iso3).gte("year", 2012).not("value", "is", null).order("year");
    const pick = s.iso3.find((i) => (data ?? []).filter((r) => r.iso3 === i).length >= 3);
    const spark = pick ? (data ?? []).filter((r) => r.iso3 === pick).map((r) => ({ year: r.year, value: Number(r.value) })) : [];
    return { prompt: s.prompt, label: s.label, spark };
  }));
  const body = { starters: out };
  if (out.some((o) => o.spark.length)) cache = { at: Date.now(), data: body };
  return Response.json(body);
}
