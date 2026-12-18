"use client";
import { AlertTriangle, RotateCcw } from "lucide-react";
import type { ErrorKind } from "@/lib/types";
import { Button } from "../ui/button";

const ERROR_TEXT: Record<ErrorKind, string> = {
  validation: "That question can't be looked up here. Try one of the suggestions.",
  usage_limit: "You've hit this hour's limit of questions. Try again after the limit resets.",
  rate_limit: "The model is busy right now. Your question is saved. Try again in a moment.",
  provider: "The model didn't respond. Your question is saved. Try again.",
  data: "The data is unavailable right now. Try again in a moment.",
};

export function ErrorBox({ kind, retryAfter, onRetry }: { kind: ErrorKind; retryAfter?: number; onRetry?: () => void }) {
  const wait = retryAfter ? ` (about ${retryAfter >= 90 ? `${Math.ceil(retryAfter / 60)} min` : `${retryAfter}s`})` : "";
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl bg-danger-bg p-3 text-sm text-danger-fg">
      <AlertTriangle className="size-4 shrink-0" aria-hidden /><span className="min-w-0 flex-1">{ERROR_TEXT[kind]}{kind === "rate_limit" || kind === "usage_limit" ? wait : ""}</span>
      {onRetry && kind !== "validation" && <Button size="sm" variant="outline" className="bg-bg text-fg" onClick={onRetry}><RotateCcw className="size-3.5" aria-hidden />Retry</Button>}
    </div>
  );
}
