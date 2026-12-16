import { z } from "zod";
import type { RunContext } from "./context";

export const searchSchema = z.object({ query: z.string().min(2).max(120), limit: z.number().int().min(1).max(5).default(3) });

export async function searchIndicators(ctx: RunContext, input: z.infer<typeof searchSchema>) {
  const hits = await ctx.store.searchIndicators(input.query, input.limit);
  if (!hits.length) return {
    indicators: [],
    guidance: "No matching indicator in the database. Tell the user what is supported (GDP growth, GDP per capita, GDP, inflation, unemployment, youth unemployment, government debt, current account, remittances, FDI, exports, imports, exchange rate, real interest rate, population, life expectancy, poverty, electricity access) and offer a nearby question.",
  };
  return {
    indicators: hits.map((h) => ({
      code: h.code, label: h.label, unit: h.unit,
      coverage: h.coverage_start && h.coverage_end ? `${h.coverage_start}-${h.coverage_end}` : "unknown",
      match: h.matched,
    })),
  };
}
