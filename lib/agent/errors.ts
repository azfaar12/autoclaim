import { DataError } from "../store/types";
import type { ErrorKind } from "../types";

export interface MappedError { kind: ErrorKind; message: string; retry_after?: number }

export const ERROR_TEXT: Record<ErrorKind, string> = {
  validation: "That isn't something I can look up. Try one of the suggestions.",
  usage_limit: "You've hit this hour's limit of questions. Try again after the limit resets.",
  rate_limit: "The model is busy right now. Your question is saved. Try again in a moment.",
  provider: "The model didn't respond. Your question is saved. Try again.",
  data: "Economic data is unavailable right now. The data import may not have run yet.",
};

/** Map any thrown error to a user-safe error kind. Never expose provider text or credentials. */
export function mapError(e: unknown): MappedError {
  if (e instanceof DataError) return { kind: "data", message: ERROR_TEXT.data };
  const any = e as any;
  const status = any?.status ?? any?.response?.status ?? any?.error?.status;
  const text = String(any?.message ?? "");
  if (status === 429 || /rate.?limit|429/i.test(text)) {
    const h = any?.headers;
    const hv = typeof h?.get === "function" ? h.get("retry-after") : h?.["retry-after"];
    let retry = hv ? Number(hv) : NaN;
    if (Number.isNaN(retry)) { const m = text.match(/try again in\s+(?:(\d+)m)?\s*([\d.]+)s/i); if (m) retry = (m[1] ? +m[1] * 60 : 0) + Math.ceil(+m[2]); }
    return { kind: "rate_limit", message: ERROR_TEXT.rate_limit, retry_after: Number.isFinite(retry) ? retry : undefined };
  }
  return { kind: "provider", message: ERROR_TEXT.provider };
}
