import { cva, type VariantProps } from "class-variance-authority";
import * as React from "react";
import { cn } from "@/lib/utils";

const variants = cva(
  "press inline-flex items-center justify-center gap-2 rounded-lg text-sm font-medium transition-colors disabled:pointer-events-none disabled:opacity-50 min-h-10 px-4",
  { variants: { variant: {
    default: "bg-fg text-bg hover:opacity-90",
    mint: "bg-accent text-[color:var(--on-accent)] hover:brightness-110 shadow-sm",
    outline: "border border-border bg-card hover:bg-mint",
    ghost: "hover:bg-mint",
  }, size: { default: "", icon: "w-10 px-0", sm: "min-h-8 px-3 text-xs" } }, defaultVariants: { variant: "default", size: "default" } },
);
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof variants> {}
export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(({ className, variant, size, ...p }, ref) => (
  <button ref={ref} className={cn(variants({ variant, size }), className)} {...p} />
));
Button.displayName = "Button";
