import { Suspense } from "react";
import { redirect } from "next/navigation";
import { GraphView } from "@/components/investigator/graph";
import { graphOn } from "@/lib/features";

export const dynamic = "force-dynamic";
export default function GraphPage() {
  if (!graphOn()) redirect("/");
  return <Suspense><GraphView /></Suspense>;
}
