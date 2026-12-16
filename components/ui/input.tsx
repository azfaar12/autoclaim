import * as React from "react";
import { cn } from "@/lib/utils";
export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(({ className, ...p }, ref) => (
  <input ref={ref} className={cn("min-h-10 w-full rounded-lg border border-border bg-bg px-3 text-sm placeholder:text-muted", className)} {...p} />
));
Input.displayName = "Input";
