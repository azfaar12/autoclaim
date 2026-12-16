import type { UnitType } from "./types";

function compact(n: number): string {
  const a = Math.abs(n);
  if (a >= 1e12) return (n / 1e12).toFixed(2) + " trillion";
  if (a >= 1e9) return (n / 1e9).toFixed(2) + " billion";
  if (a >= 1e6) return (n / 1e6).toFixed(2) + " million";
  return n.toLocaleString("en-US", { maximumFractionDigits: 0 });
}

export function formatValue(v: number, unitType: UnitType, unit = ""): string {
  switch (unitType) {
    case "percent": return `${v.toFixed(1)}%`;
    case "rate": return /%/.test(unit) ? `${v.toFixed(1)}%` : v.toLocaleString("en-US", { maximumFractionDigits: 2 });
    case "years": return `${v.toFixed(1)} years`;
    case "currency": return /LCU/i.test(unit) ? v.toLocaleString("en-US", { maximumFractionDigits: 2 }) : (Math.abs(v) >= 1e6 ? "US$" + compact(v) : "US$" + v.toLocaleString("en-US", { maximumFractionDigits: 0 }));
    case "count": return compact(v);
  }
}
/** Percentage-point difference of a rate series; plain difference otherwise. */
export function formatDelta(v: number, unitType: UnitType, unit = ""): string {
  const sign = v > 0 ? "+" : v < 0 ? "−" : "";
  const a = Math.abs(v);
  if (unitType === "percent" || (unitType === "rate" && /%/.test(unit))) return `${sign}${a.toFixed(1)} pp`;
  return sign + formatValue(a, unitType, unit);
}
export const formatPct = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)}%`;
