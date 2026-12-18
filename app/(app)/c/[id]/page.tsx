import { notFound } from "next/navigation";
import Link from "next/link";
import { InvestigatorChat } from "@/components/investigator/chat";
import { loadMessages } from "@/lib/chat/service";
import { serverClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

export default async function ConversationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  const db = await serverClient();
  const { data: u } = await db.auth.getUser();
  const { data: conv } = await db.from("conversations").select("id,owner_id,kind").eq("id", id).maybeSingle();
  if (!u.user || !conv || conv.owner_id !== u.user.id) notFound(); // someone else's id looks like it does not exist
  const msgs = await loadMessages(db, id);
  if (conv.kind !== "investigator") {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="surface max-w-md rounded-2xl p-6 text-center">
          <h1 className="headline text-lg font-semibold">This chat is from an earlier version</h1>
          <p className="mt-2 text-sm text-muted">It was created before the Ford and GM investigator and can no longer be opened. You can delete it from the sidebar.</p>
          <Link href="/" className="mt-4 inline-flex min-h-10 items-center rounded-xl bg-accent px-4 text-sm font-medium text-[color:var(--on-accent)]">Start a new chat</Link>
        </div>
      </div>);
  }
  return <InvestigatorChat key={id} conversationId={id} initialMessages={msgs} />;
}
