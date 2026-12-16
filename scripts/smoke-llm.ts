import "dotenv/config";
import { HumanMessage } from "@langchain/core/messages";
import { makeModel, toolDefs } from "../lib/agent/run";

/** Real LangChain + Groq tool-call smoke test. Fails non-zero when the model does not emit a valid tool call. */
async function main() {
  if (!process.env.GROQ_API) throw new Error("GROQ_API is not set");
  const model = makeModel().bindTools(toolDefs());
  console.log("model:", process.env.GROQ_MODEL || "openai/gpt-oss-120b");
  const res = await model.invoke([new HumanMessage("Resolve these for me: Pakistan and the G7. Use your tool.")]);
  const calls = res.tool_calls ?? [];
  console.log("tool calls:", JSON.stringify(calls));
  if (!calls.some((c) => c.name === "resolve_countries" && Array.isArray(c.args?.names))) { console.error("FAIL: no valid resolve_countries call"); process.exit(1); }
  console.log("OK");
}
main().catch((e) => { console.error("FAIL:", e?.status ?? "", String(e?.message ?? e).slice(0, 300)); process.exit(1); });
