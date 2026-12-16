import { notFound } from "next/navigation";
import { Chat } from "@/components/chat";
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
  return conv.kind === "investigator" ? <InvestigatorChat key={id} conversationId={id} initialMessages={msgs} /> : <Chat key={id} conversationId={id} initialMessages={msgs} />;
}
