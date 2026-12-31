export interface GraphHit { id: string; kind: string; kind_name: string; name: string; detail: string | null; links: number }
export interface GraphGroup { key: string; says: string; kind: string; kind_name: string; count: number; first: { id: string; name: string }[] }
export interface GraphEntity { id: string; kind: string; kind_name: string; name: string; facts: Record<string, any>; groups: GraphGroup[] }
export interface GraphLink {
  id: string; link: number; kind: string; name: string; detail: string | null; years: string | null; from: string | null; known_on: string | null;
  facts: Record<string, any>; quote: string | null; locator: string | null; source: { title: string; publisher: string; url: string | null; published: string | null };
}

const PLURAL: Record<string, string> = { Company: "companies", "Vehicle system": "vehicle systems" };
export const kindPlural = (kind: string, n: number) => (n === 1 ? kind.toLowerCase() : PLURAL[kind] ?? `${kind.toLowerCase()}s`);

/** The facts worth showing about a thing, as label and text. Anything not listed here stays out of the page. */
export function factLines(e: Pick<GraphEntity, "kind" | "facts">): [string, string][] {
  const f = e.facts, n = (v: unknown) => (typeof v === "number" ? v.toLocaleString("en-US") : null);
  const lines: [string, unknown][] =
    e.kind === "recall" ? [["Subject", f.subject], ["Received", f.date], ["Vehicles potentially affected", n(f.vehicles)], ["What happened", f.summary], ["Cause, in Ford's words", f.cause]]
    : e.kind === "investigation" ? [["Subject", f.subject], ["Opened", f.opened], ["Closed", f.closed ?? "still open"], ["Summary", f.summary]]
    : e.kind === "engine" ? [["Size", f.litres ? `${f.litres} litres, ${f.cylinders} cylinders` : null], ["Fuel", f.fuel], ["Engine family", f.family]]
    : e.kind === "event" ? [["Kind", f.type], ["Started", f.started], ["Ended", f.ended], ["In the source's words", f.description]]
    : e.kind === "rule" ? [["Title", f.title], ["Kind", f.type], ["Signed", f.signed], ["Published", f.published], ["Covers", f.covers]]
    : [];
  return lines.filter((l): l is [string, string] => typeof l[1] === "string" && l[1].trim() !== "").map(([k, v]) => [k, v.replace(/\s+/g, " ")]);
}

/** One short line with what is known about a link itself. */
export function linkLine(x: Pick<GraphLink, "years" | "facts" | "detail" | "from" | "known_on">): string {
  const f = x.facts, out: string[] = [];
  if (x.detail) out.push(x.detail);
  if (x.years) out.push(`model years ${x.years}`);
  if (Array.isArray(f.parts)) out.push([...new Set(f.parts.map((p: { name: string }) => p.name))].slice(0, 3).join(", "));
  if (typeof f.complaints === "number") out.push(`${f.complaints.toLocaleString("en-US")} complaints, ${f.crashes} with a crash, ${f.fires} with a fire`);
  if (typeof f.vehicles_seen === "number") out.push(`seen on ${f.vehicles_seen.toLocaleString("en-US")} vehicles`);
  if (f.share_of_its_sales_pct) out.push(Object.entries(f.share_of_its_sales_pct as Record<string, number>).sort().reverse().map(([y, v]) => `${v}% of its sales in ${y}`).join(", "));
  if (x.from) out.push(`since ${x.from}`);
  return out.map((s) => s.charAt(0).toUpperCase() + s.slice(1)).join(". ");
}

export interface Placed { group: GraphGroup; side: "left" | "right"; top: number; height: number }
export const ROW = 30, HEAD = 34, GAP = 18;

/** Groups on both sides of the centre, balanced by height; at most `max` links are drawn in all. */
export function layout(groups: GraphGroup[], max = 40): { placed: Placed[]; height: number } {
  const each = Math.max(1, Math.floor(max / Math.max(1, groups.length)));
  const h = { left: 0, right: 0 };
  const placed = groups.map((g): Placed => {
    const first = g.first.slice(0, each), height = HEAD + first.length * ROW + (g.count > first.length ? ROW : 0);
    const side = h.right <= h.left ? "right" : "left", top = h[side];
    h[side] += height + GAP;
    return { group: { ...g, first }, side, top, height };
  });
  const height = Math.max(260, h.left - GAP, h.right - GAP);
  const off = { left: (height - Math.max(0, h.left - GAP)) / 2, right: (height - Math.max(0, h.right - GAP)) / 2 };
  return { placed: placed.map((p) => ({ ...p, top: p.top + off[p.side] })), height };
}
