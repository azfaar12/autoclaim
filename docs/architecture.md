# Architecture

AutoClaim is an evidence-first chatbot for Ford and GM U.S. sales, NHTSA recalls and SEC filings. This page explains how the pieces fit together and why. For setup see the [README](../README.md); for the rules a change must not break see [`CLAUDE.md`](../CLAUDE.md); for the risk and control table see [`guardrails.md`](guardrails.md); for the individual decisions see [`adr/`](adr/).

## Design principles

1. **The model never produces a measured number.** Figures come from typed, read-only tools and deterministic builders. Model text is checked against them before it is shown.
2. **Source text is data, never instructions.** Retrieved passages are neutralised and cannot change what an agent does.
3. **Every claim points to evidence.** Citations resolve to a stable id, a page and a passage.
4. **Say what is missing.** If the corpus cannot answer, the answer says so instead of filling the gap from model memory.
5. **Degrade, don't fail.** When the model is rate limited, the verified answer is still returned.

## System overview

```mermaid
flowchart LR
    U([Browser]) -->|chat, upload| N["Next.js 16<br/>UI + auth proxy"]
    N -->|"Supabase JWT"| F["FastAPI<br/>/v1/*"]
    F -->|"verify JWT<br/>check chat owner"| FU["Follow-up<br/>resolver"]
    FU --> P["Planner<br/>(rules)"]
    P --> G["LangGraph runner"]
    G --> T["Typed read-only tools<br/>+ answer builders"]
    G -.->|"some routes"| A["Model agents<br/>Sales · Filings · Quality"]
    G -.->|"general questions"| S["General agent<br/>(SQL + filing search)"]
    T --> D[("Supabase Postgres<br/>corpus + chats + RLS")]
    A --> L{{"Groq<br/>gpt-oss-120b / 20b / Qwen"}}
    S --> L
    S -->|"validated SELECT<br/>read-only"| D
    G --> V["Claim validator<br/>+ number check"]
    V -->|"SSE events"| N
    N -->|stream| U
```

| Layer | What it does | Why it exists |
|---|---|---|
| **Next.js** (`app/`, `components/`, `lib/`) | Renders the chat, answers, charts and the evidence drawer. Signs the user in and forwards the access token. Streams server-sent events through unbuffered. | Keeps the browser thin. Holds no secrets and is not trusted as an identity source. |
| **FastAPI** (`backend/investigator/api`) | Re-verifies the JWT, checks chat ownership, applies rate limits, and is the only writer of investigator turns. | One writer removes dual-write races. Python owns PDF extraction and table checks. |
| **Follow-up resolver** (`graph/followup.py`) | Completes short messages such as "what about 2024?" from the chat's last three turns. | Without it every message is read alone. |
| **Planner** (`graph/planner.py`) | Rule-based routing of a question to a route, company and cutoff. No model. | Cheap, predictable and testable. |
| **LangGraph runner** (`graph/runner.py`) | Runs the route as a state graph and handles partial failure. | Parallel branches, one place for status and timing. |
| **Tools and builders** (`tools/`, `domain/`) | Parameterised read-only queries and the code that turns results into answers. | Numbers are computed, never generated. |
| **Model agents** (`agents/`) | Research narrative evidence (filings, recalls) and write the general query plan. | Models are good at reading text, not at arithmetic. |
| **Postgres** | The corpus, chats, runs, messages and events, with row-level security. | One store, with access rules enforced by the database. |

## How a question flows

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as Next.js
    participant F as FastAPI
    participant R as Resolver + planner
    participant G as LangGraph
    participant M as Groq
    B->>N: question
    N->>F: POST /v1/investigations (JWT)
    F->>F: ownership, rate limit, store the user message
    F->>R: screen, resolve follow-up, plan
    R->>G: standalone question + route
    G->>G: coordinator, then sales (verified tools)
    F-->>B: headline (verified)
    par optional agents
        G->>M: filings research
    and
        G->>M: recall research
    end
    G->>G: join, then validate claims
    F->>M: write the summary (streamed)
    M-->>B: tokens
    F->>F: check every figure in the summary
    F-->>B: answer_ready, done
```

1. **Screen.** Length, control characters, prompt injection and investment advice are rejected in code before anything else runs. The decline is a plain generic line; the reason is written to the server log only.
2. **Resolve.** If the chat has earlier turns and the message looks like a follow-up, it is rewritten as a standalone question (see below).
3. **Plan.** The planner picks a route. A canned route answers one story each. If the question names something outside that story (another model, period or subject) it goes to the general path.
4. **Run.** The graph runs the builders and, on some routes, model agents. Each claim must cite evidence from this run's tool results.
5. **Summarise.** A model writes a short summary from the verified payload. Any figure in it that is not in the payload causes the summary to be discarded and the deterministic text to be shown instead.
6. **Persist and stream.** The answer, its evidence snapshot and the event log are stored in one transaction. Only then is `answer_ready` sent.

Events streamed to the UI: `headline`, `token`, `summary_final`, `answer_ready`, `done`.

## Routes

| Route | Example question | Path |
|---|---|---|
| `ford_sequential`, `ford_models` | Why did Ford sell fewer vehicles in Q3 2025? | Deterministic builder |
| `gm_peer` | Did GM's deliveries also fall? | Deterministic builder |
| `delivery_hold`, `lost_sales`, `bolt` | Was there a delivery hold behind the F-Series decline? | Builder plus Filings and Quality agents |
| `year_review` | How did F-Series do in 2021? | Builder |
| `recall_timeline` | When were the most Ford vehicles recalled? | Builder |
| `forecast` | What can we say about Ford sales over the next two years? | Computed estimate, labelled as a projection |
| `sql` | Which Ford models appear in the most recall campaigns? | General agent |
| `document` | What does the attached document say about X? | Chat-private documents |
| `coverage` | What data is missing for Ford and GM sales? | Coverage report |
| `refused`, `unsupported` | Prompt injection, advice, off-topic | No tools, no model |

Specific rules come before generic ones. When in doubt, a question goes to `sql`.

## The general path

For questions the fixed routes cannot answer. One model call plans two things, and application code does the rest:

- **A query.** The model sees five curated views in an `analytics` schema (`sales_figures`, `annual_us_sales`, `recall_campaigns`, `recall_vehicles`, `documents`) and writes one `SELECT`. Code then parses it with `sqlglot` (one statement, `SELECT` only, allowed views and functions only), runs it on a read-only connection as the `analytics_reader` database role with a 6-second timeout and a 100-row cap, and shows the query under the table.
- **A filing search.** For what a company said (tariffs, outlook, risks) the model gives keywords. The newest matching passage per filing is retrieved through the Toolbox, so cutoffs and chat-private rules apply, and is shown as a quote.

The summary model is then given the rows and quotes and writes the answer. Its figures are checked against them. Sales figures carry their source reference (`evidence_id`), which is checked against the database; up to 10 become findings that open the source page. Other results, such as recall counts, are labelled as derived because their rows are not linked to a page. `SQL_AGENT=0` turns the path off.

## Follow-up questions

```mermaid
flowchart LR
    M["New message"] --> S{"Passes the<br/>input screen?"}
    S -->|no| X["Decline"]
    S -->|yes| Q{"Looks like a<br/>follow-up?"}
    Q -->|no| P["Planner"]
    Q -->|yes| R{"A rule<br/>completes it?"}
    R -->|yes| C["Check"]
    R -->|no| L["One small model call"] --> C
    C -->|"ok"| P2["Planner with the<br/>standalone question"]
    C -->|"fails"| P
```

- **Memory.** After each answer the server saves the standalone question and a one-line answer in the chat's saved state, keeping the last three. Declined questions are not remembered. The browser cannot write this state.
- **Rules first.** Changing the year or quarter ("what about 2024?") and swapping the model or company ("and the Mustang?") cost nothing.
- **Model only when needed.** Messages such as "why did it fall?" get one small model call that returns a rewritten question and nothing else.
- **Checked output.** The rewrite must pass the input screen, stay under 300 characters, and use only numbers already in the message or earlier questions. Otherwise the original message is used.
- **Visible.** The answer shows "Understood as: …" and the user's own message is never altered.

## Where LangGraph is used

`graph/runner.py` builds a `StateGraph`: **coordinator → sales → (filings ‖ quality) → join → validate**. It runs the deterministic builders, optional model agents in parallel branches, partial-failure handling and the final validation. Each model agent is a `create_agent` tool loop, which runs on LangGraph. Groq cannot combine tool calling with JSON mode, so an agent is a tool loop followed by a constrained extraction call.

## Evidence and cutoffs

- **Evidence ids** are `ev:{file}@{sha12}.{parser}:{locator}`. They are stable per file hash and parser version, so a citation always resolves to the same bytes. Saved answers snapshot their evidence, so a re-import never changes history.
- **"As of" cutoffs** only use documents published on or before the cutoff. Undated documents are excluded. Cutoff answers do not use the general query path.
- **Table cells** keep a printed value, "none reported" (`-`) and "not meaningful" (`N/A`) distinct. A zero is never treated as missing.

## Data model

The corpus lives in Postgres:

| Table | Holds |
|---|---|
| `sources`, `source_versions` | Hash-pinned files. `scope_conversation_id` marks documents private to one chat. |
| `passages` | Full-text passages from filings and releases. |
| `source_tables`, `source_cells` | Extracted sales tables with page and bounding box. |
| `sales_observations`, `annual_sales` | Verified quarterly and annual figures. |
| `campaigns`, `dealer_notices` | NHTSA recalls and dealer notices. |
| `agent_cache` | Cached plans and findings, keyed by question, cutoff, corpus version and model. |
| Chats, runs, messages, events | Row-level security, owner only. |

Schema changes are Alembic revisions in `backend/alembic/versions` (raw SQL, additive).

## Ingestion

```mermaid
flowchart LR
    M["manifest.json<br/>names, sources, sha256"] --> C[catalog]
    U["UI upload<br/>(corpus or one chat)"] --> C
    C --> I{importers}
    I --> S["sales tables<br/>(layout-checked)"]
    I --> N["PDF / HTML passages"]
    I --> R["NHTSA recalls<br/>+ dealer notices"]
    I --> Y["10-K annual tables"]
    S & N & R & Y --> DB[("Postgres")]
```

The manifest is split in two: `manifest.json` lists the shared corpus and is tracked in git, and `manifest.uploads.json` lists documents attached to single chats and is never committed.

Imports are idempotent and atomic per file version: unchanged hashes are skipped and a failed file rolls back. Each sales layout is verified with percent-change and total reconciliation checks before it is marked `verified`. Uploads can go to the shared corpus or to one chat only.

## Deleting a chat

`DELETE /v1/conversations/{id}` (called by the Next.js route) removes everything a chat owns, in this order:

1. **Files.** The original uploads in the corpus folder and their entries in `manifest.uploads.json`. Only files named `chat-…` can be removed this way, so a shared-corpus file is never touched.
2. **Cached findings** that quote those files.
3. **The conversation row**, which cascades to messages, runs, events, answer snapshots, the documents and everything extracted from them.

If a file cannot be deleted the request fails and the chat is kept, so a retry can finish. A **sweeper** is the backup: at startup and every 6 hours it removes chat files and manifest entries whose chat no longer exists. It reads the manifest before the chat list and skips anything younger than an hour, so a chat created while it runs is never touched; unregistered `chat-…` files older than an hour are also removed. Chats with private documents also bypass the agent cache, so their findings are never shared with another chat.

## Model usage and limits

The Groq free tier allows 8,000 tokens per minute and 100 requests per day on `gpt-oss-120b`. To stay inside it:

- Agents run one at a time inside a token budget (`core/limits.py`).
- Results are cached in `agent_cache`.
- `gpt-oss-20b`, then `qwen/qwen3.8-27b`, take over when the first model is exhausted.
- A general question costs about two requests; a follow-up that needs the model costs one more.
- When every model is limited the deterministic answer is still returned, with a "partial" note.

## Security boundaries

| Boundary | Control |
|---|---|
| Browser to API | Supabase JWT, re-verified in FastAPI (ES256 via JWKS), with a conversation ownership check. |
| Secrets | `DATABASE_URL`, `GROQ_API` and the service role key stay server-side and are redacted from logs and errors. |
| Tools | Read-only and parameterised. The general agent may only run a validated single `SELECT` over the `analytics` views, as the `analytics_reader` database role that can read nothing else (migration 0011). Typed and untyped functions are both allow-listed. |
| Private documents | Every corpus query goes through the Toolbox cutoff and scope predicate, or through views that exclude scoped rows. The corpus tables are also closed to the database API itself (migration 0010), so a signed-in user or guest cannot read them directly. |
| Model output | Claims must cite this run's evidence, causal wording is downgraded when no source states a cause, and every figure, year and quarter in a summary is checked against the verified payload. |
| Logs | Every log line, including tracebacks, is redacted for keys, tokens, passwords and database URLs. |

## Code map

```
app/  components/  lib/          Next.js UI, auth proxy and thin route handlers
backend/investigator/
  api/        FastAPI routes (investigations, sources, corpus, health)
  core/       config, auth, guardrails, rate limits
  graph/      planner, follow-up resolver, LangGraph runner
  agents/     model agents, claim validator, general (SQL) agent
  domain/     answer builders, calculations, evidence ids, forecast
  tools/      typed read-only tools over the corpus
  services/   investigation service, summary streaming, agent cache
  ingest/     catalog, importers, fetcher, upload
  db/         connection, migrations wrapper
backend/alembic/                 schema revisions
docs/                            this page, guardrails, ADRs, acceptance results, process flows
```

## Known limits

- Routing is keyword-based. A phrasing the rules do not know goes to the general path.
- Follow-ups only carry the subject of the last 3 turns; they do not carry a full conversation.
- The data window is limited (see the coverage page). Causes that no document states are reported as not established.