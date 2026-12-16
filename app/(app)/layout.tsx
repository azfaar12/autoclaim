import { redirect } from "next/navigation";
import { AppShell } from "@/components/app-shell";
import { serverClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const db = await serverClient();
  const { data } = await db.auth.getUser();
  if (!data.user) redirect("/login");
  return <AppShell guest={!!data.user.is_anonymous} email={data.user.email ?? null}>{children}</AppShell>;
}
