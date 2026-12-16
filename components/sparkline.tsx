export function Sparkline({ points }: { points: { year: number; value: number }[] }) {
  if (points.length < 2) return <div className="h-8 text-xs text-muted">no data</div>;
  const w = 120, h = 32, vs = points.map((p) => p.value), min = Math.min(...vs), max = Math.max(...vs), span = max - min || 1;
  const d = points.map((p, i) => `${i ? "L" : "M"}${((i / (points.length - 1)) * w).toFixed(1)} ${(h - 3 - ((p.value - min) / span) * (h - 6)).toFixed(1)}`).join(" ");
  return <svg viewBox={`0 0 ${w} ${h}`} className="h-8 w-full text-fg" role="img" aria-label={`Trend ${points[0].year} to ${points.at(-1)!.year}`}><path d={d} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /></svg>;
}
