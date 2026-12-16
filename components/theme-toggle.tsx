"use client";
import { Monitor, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "./ui/button";

type Mode = "light" | "dark" | "system";
const apply = (m: Mode) => {
  const dark = m === "dark" || (m === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
};

export function ThemeToggle() {
  const [mode, setMode] = useState<Mode>("system");
  useEffect(() => {
    setMode((localStorage.getItem("theme") as Mode) || "system");
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const on = () => (localStorage.getItem("theme") || "system") === "system" && apply("system");
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  const next: Record<Mode, Mode> = { light: "dark", dark: "system", system: "light" };
  const Icon = mode === "light" ? Sun : mode === "dark" ? Moon : Monitor;
  return (
    <Button variant="ghost" size="icon" aria-label={`Theme: ${mode}. Switch to ${next[mode]}`} title={`Theme: ${mode}`}
      onClick={() => { const n = next[mode]; setMode(n); localStorage.setItem("theme", n); apply(n); }}>
      <Icon className="size-4" aria-hidden />
    </Button>
  );
}
