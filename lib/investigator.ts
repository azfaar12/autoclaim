export const BACKEND_URL = () => process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

export type ClaimStatus = "measured" | "projection" | "attributed_by_company" | "contextual" | "unsupported";
export interface InvClaim { text: string; status: ClaimStatus; evidence: string[]; derived: string[] }
export interface InvDerived { id: string; operation: string; inputs: string[]; unit: string; result: number | null; display: string }
export interface InvEvidence {
  id: string; source_file: string; source_version: string; locator: string; excerpt?: string | null;
  source_id?: string; publisher_url?: string | null; doc_type?: string | null; accession?: string | null;
  publication_date?: string | null; publication_provenance?: string | null;
}
export interface RankRow { rank: number; model: string; q2: number; q3: number; diff: number; pct: number | null; share_of_net_pct: number | null; evidence: string[]; derived: string }
export interface Branch { agent: string; status: "complete" | "partial" | "skipped"; detail: string; ms: number }
export interface InvTable { title?: string; rows?: any[]; branches?: Branch[]; tool_calls?: number; llm_calls?: number; [k: string]: any }
export interface InvPayload {
  schema_version: number; kind: "investigation";
  question: string; direct_answer: string; scope: Record<string, string | null | string[]>;
  claims: InvClaim[]; derived: Record<string, InvDerived>; evidence: Record<string, InvEvidence>;
  tables: InvTable[]; gaps: string[]; sections?: { heading: string; text: string }[];
  summary?: { text: string; source: "model" | "deterministic"; model: string | null; note?: string };
  meta: { route: string; cutoff: string | null; tool_calls: number; llm_calls: number; tokens?: number; seconds: number; mode: string; branches: Branch[]; interpreted_as?: string };
}
export type InvEvent =
  | { type: "branch_start"; agent: string; filter?: Record<string, unknown> }
  | { type: "tool_finish"; agent: string; tool: string; rows: number; ms: number; status: string; args?: Record<string, string> }
  | { type: "evidence_available"; id: string; file: string; locator: string }
  | { type: "partial_failure"; agent: string; reason: string; retry_after?: number | null }
  | { type: "answer_ready"; payload: InvPayload; message_id: string; replayed?: boolean }
  | { type: "error"; kind: "validation" | "usage_limit" | "rate_limit" | "provider" | "data"; message: string; retry_after?: number }
  | { type: "headline"; text: string }
  | { type: "summary_start"; model: string }
  | { type: "token"; text: string }
  | { type: "summary_replaced"; reason: string }
  | { type: "summary_final"; model: string }
  | { type: "done"; status: string };

export const STARTERS = [
  { prompt: "Why did Ford sell fewer vehicles in the U.S. in Q3 2025?", label: "Ford · Q2→Q3 2025 sales" },
  { prompt: "Did GM's U.S. deliveries also fall from Q2 to Q3 2025?", label: "GM · peer comparison" },
  { prompt: "Investigate the F-Series decline. Was there a delivery hold that could explain it?", label: "Ford · quality evidence" },
  { prompt: "How much did GM accrue when it expanded the Bolt recall in 2021, and what reimbursement did it recognize?", label: "GM · Bolt recall accounting" },
  { prompt: "As of October 1, 2025, what public evidence did we have about Ford's Q3 sales? What did the earnings filing add later?", label: "Ford · point-in-time cutoff" },
  { prompt: "Looking at the last 5 years, what can we say about the next 2 years of car sales for Ford?", label: "Ford · 2-year outlook (estimate)" },
  { prompt: "What data is not in the corpus for Ford and GM sales?", label: "Coverage and gaps" },
];

/** Longest text set as a heading: about one and a half lines. */
const HEADING_MAX = 130;

/** Splits an answer into a short heading and body text. "U.S." and "vs." do not end a sentence, and a bare "Yes." takes the next one with it. */
export function splitAnswer(text: string): { heading: string; body: string } {
  let cut = text.length;
  const ends = /(?<!\bU\.S|\bvs)[.!?](?=\s+["“(]?[A-Z0-9])/g;
  for (let m = ends.exec(text); m; m = ends.exec(text)) {
    if (m.index + 1 >= 25) { cut = m.index + 1; break; }
  }
  let heading = text.slice(0, cut), body = text.slice(cut).trim();
  if (heading.length > HEADING_MAX) {                       // a long first sentence: break at its colon or semicolon, else it is all body text
    const at = heading.search(/[:;]\s/);
    if (at >= 15 && at <= HEADING_MAX) {
      const rest = text.slice(at + 1).trim();
      heading = text.slice(0, at);
      body = rest.charAt(0).toUpperCase() + rest.slice(1);
    } else { heading = ""; body = text; }
  }
  return { heading, body };
}

/** A link is only rendered when it is a plain https URL (never javascript:, data: or http:). */
export function safeHttps(url?: string | null): string | undefined {
  if (!url) return undefined;
  try { const u = new URL(url); return u.protocol === "https:" ? u.href : undefined; } catch { return undefined; }
}
