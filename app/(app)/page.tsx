import { InvestigatorChat } from "@/components/investigator/chat";

export default async function Home({ searchParams }: { searchParams: Promise<{ new?: string }> }) {
  const { new: n } = await searchParams;
  return <InvestigatorChat key={n ?? "home"} conversationId={null} initialMessages={[]} />;
}
