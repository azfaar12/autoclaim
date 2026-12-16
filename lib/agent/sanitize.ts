import type { ValueMap } from "../types";

export interface Sanitized { content: string; followups: string[]; violations: string[]; used: string[] }

const NUM = /(?<![\w.$])[-−+]?(?:US)?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s?(?:%|pp\b|trillion\b|billion\b|million\b))?(?![\w])/g;

function scaleOf(s: string) { return /trillion/i.test(s) ? 1e12 : /billion/i.test(s) ? 1e9 : /million/i.test(s) ? 1e6 : 1; }
function decimals(raw: string) { const m = raw.replace(/[^\d.]/g, "").split("."); return m[1]?.length ?? 0; }

/** Strip free-floating numbers that don't map to a tool value; relink ones that match exactly. */
export function sanitize(text: string, values: ValueMap): Sanitized {
  const violations: string[] = [];
  const used = new Set<string>();
  let followups: string[] = [];
  let body = text.replace(/\r/g, "");
  const fm = body.match(/\n?\s*\**FOLLOW-?UPS?:?\**\s*(.+)$/im);
  if (fm) {
    followups = fm[1].split("|").map((s) => s.replace(/^[\s\-•*"“]+|[\s"”*]+$/g, "")).filter((s) => s.length > 2 && s.length < 120).slice(0, 3);
    body = body.slice(0, fm.index).trimEnd();
  }
  // protect valid tokens, drop invalid ones
  const tokens: string[] = [];
  body = body.replace(/(?<![\w])[-\u2010\u2011\u2212]?\{\{\s*(?:v:\s*)?(v_\d+)\s*\}\}(?:[\s\u00a0\u202f]*(?:%|pp\b|percentage[ -]points?\b|percent\b))?/g, (m0: string, id: string) => {
    if (!values[id]) { violations.push(`unknown value id ${id}`); return ""; }
    used.add(id); tokens.push(id); return `\u0001${tokens.length - 1}\u0002`;
  });
  const entries = Object.values(values);
  body = body.replace(NUM, (m, offset: number, str: string) => {
    if (m.startsWith("+") || m.startsWith("-") || m.startsWith("−")) { /* sign handled below */ }
    const core = m.replace(/^[-−+]/, "").replace(/^US/, "").replace("$", "");
    const n = parseFloat(core.replace(/,/g, ""));
    if (Number.isNaN(n)) return m;
    const hasUnit = /[%]|pp|trillion|billion|million/i.test(m);
    const isYear = !hasUnit && /^\d{4}$/.test(core) && n >= 1900 && n <= 2100;
    if (isYear) return m;
    if (/[A-Za-z][-\u2010\u2011\u2212]$/.test(str.slice(0, offset + (/^[-\u2010\u2011\u2212]/.test(m) ? 1 : 0))) && !hasUnit && /^\d{1,3}$/.test(core)) return m; // COVID-19, G-20
    if (!hasUnit && !core.includes(".") && !m.includes("$") && !core.includes(",") && n <= 12) return m; // counts like "8 countries"
    // list-style markers "1." at line start
    if (/(^|\n)\s*$/.test(str.slice(0, offset)) && str[offset + m.length] === ".") return m;
    const scaled = n * scaleOf(m);
    const d = decimals(core);
    const hit = entries.find((e) => {
      const t = Math.abs(e.value);
      return [t, t / 1, ].some((x) => Math.abs(x - scaled) <= 0.5 * Math.pow(10, -d) + 1e-9) ||
        (scaleOf(m) > 1 && Math.abs(t / scaleOf(m) - n) <= 0.5 * Math.pow(10, -d) + 1e-9);
    });
    // the model echoed the figure right after its own token: drop the duplicate
    const prev = /\u0001(\d+)\u0002[\s(]*$/.exec(str.slice(0, offset));
    if (hit && prev && tokens[+prev[1]] === hit.id) return "";
    if (hit) { used.add(hit.id); tokens.push(hit.id); return `\u0001${tokens.length - 1}\u0002`; }
    violations.push(`ungrounded number "${m.trim()}"`);
    return "[figure removed]";
  });
  body = body.replace(/\u0001(\d+)\u0002/g, (_, i) => `{{v:${tokens[+i]}}}`);
  return { content: body.trim(), followups, violations, used: [...used] };
}

/** Plain text of a stored answer (tokens expanded) for chat history sent back to the model. */
export function expandTokens(text: string, values: ValueMap | null | undefined) {
  return text.replace(/\{\{v:([\w-]+)\}\}/g, (_, id) => values?.[id]?.display ?? "");
}
