<div align="center">

# AutoClaim

**Ask about Ford and GM. See the proof.**

An evidence-first chatbot for investigating Ford and GM U.S. sales, NHTSA recalls and SEC filings.
Every number links to the source page it came from, calculations are shown, and anything the documents cannot establish is labelled as such.

</div>

---

## What it does

| | |
|---|---|
| **Verified answers** | Numbers come from typed tools over parsed sales tables, recall records and filings. A validator checks each claim in code before it is shown. |
| **Streaming summary** | A model writes a short plain-language summary and streams it. Every figure in it is checked against the verified result, and the summary is discarded if one does not match. |
| **Source viewer** | Click any `[n]` to open the exact PDF page with the extracted row highlighted. |
| **Ad hoc questions** | Questions the fixed question types do not cover are answered from a read-only query over the figures and a search of the filing text. The query sits under the table, and sales figures link to their source page as findings. |
| **Your own documents** | Add a document to the shared corpus, or attach one to a single chat so only that chat can read and cite it. |
| **Honest gaps** | A coverage page shows which quarters and sources are in the corpus, which are missing, and why. |
| **Forecasts** | A transparent seasonal projection with backtest error. It is always labelled an estimate, never a measured fact. |

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/media/home-light.png" alt="Home, light theme"><br><sub>Home (light)</sub></td>
<td width="50%"><img src="docs/media/home-dark.png" alt="Home, dark theme"><br><sub>Home (dark)</sub></td>
</tr>
<tr>
<td><img src="docs/media/answer-why.png" alt="A verified answer with findings"><br><sub>Verified answer with findings and calculations</sub></td>
<td><img src="docs/media/answer-dark.png" alt="Streamed summary checked against the verified result"><br><sub>Streamed summary, checked against the verified result</sub></td>
</tr>
<tr>
<td><img src="docs/media/evidence.png" alt="Source drawer with the extracted row and original page"><br><sub>Source drawer: extracted row plus the original page</sub></td>
<td><img src="docs/media/answer-sql.png" alt="SQL agent result"><br><sub>SQL agent: a table, with the query one click away</sub></td>
</tr>
<tr>
<td><img src="docs/media/corpus.png" alt="Corpus and coverage page"><br><sub>Corpus and coverage</sub></td>
<td><img src="docs/media/dialog-chat.png" alt="Attach a document to one chat"><br><sub>Attach a document to one chat (the sidebar button adds to the whole corpus)</sub></td>
</tr>
</table>

<details>
<summary>Click a citation: the source opens beside the answer</summary>

<img src="docs/media/demo-evidence.gif" alt="Opening the source drawer from a citation" width="820">
</details>

## Architecture

A longer explanation of every part is in [`docs/architecture.md`](docs/architecture.md).

```mermaid
flowchart LR
    U([Browser]) -->|chat, upload| N["Next.js 16<br/>UI + auth proxy"]
    N -->|"Supabase JWT"| F["FastAPI<br/>/v1/*"]
    F -->|"verify JWT<br/>check chat owner"| P["Planner<br/>(rules)"]
    P --> G["LangGraph runner"]
    G --> T["Typed read-only tools<br/>+ answer builders"]
    G -.->|"some routes"| A["Model agents<br/>Sales · Filings · Quality"]
    G -.->|"ad hoc"| S["SQL agent"]
    T --> D[("Supabase Postgres<br/>corpus + chats + RLS")]
    A --> L{{"Groq<br/>gpt-oss-120b / 20b"}}
    S --> L
    S -->|"validated SELECT<br/>read-only"| D
    G --> V["Claim validator<br/>+ number check"]
    V -->|"SSE events"| N
    N -->|stream| U
```

**Request flow**

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as Next.js
    participant F as FastAPI
    participant G as LangGraph
    participant M as Groq
    B->>N: question
    N->>F: POST /v1/investigations (JWT)
    F->>F: guardrails, ownership, rate limit
    F->>G: plan(question)
    G->>G: coordinator, then sales (verified tools)
    F-->>B: headline (verified)
    par optional agents
        G->>M: filings research
    and
        G->>M: quality research
    end
    G->>G: join, then validate claims
    F->>M: write the summary (streamed)
    M-->>B: tokens
    F->>F: check every figure in the summary
    F-->>B: answer_ready, done
```

- **The model never produces a number on its own.** Figures come from typed, parameterised, read-only tools. The model researches, summarises and (for ad hoc questions) writes a SELECT that is validated before it runs.
- **Evidence ids** (`ev:{file}@{sha12}.{parser}:{locator}`) are stable per file hash and parser version, so a citation always resolves to the same bytes.
- **"As of" cutoffs** only use documents published on or before the cutoff. Undated documents are excluded.
- **Source text is data, never instructions.** Retrieved passages cannot change the agents' behaviour.

### Routes

The planner is rule-based and picks a route per question:

| Route | Example question |
|---|---|
| `ford_sequential`, `ford_models` | Why did Ford sell fewer vehicles in Q3 2025? Which models contributed? |
| `gm_peer` | Did GM's deliveries also fall? |
| `delivery_hold`, `lost_sales`, `bolt` | Was there a delivery hold behind the F-Series decline? |
| `year_review` | How did F-Series do in 2021, and which model had the most recalls? |
| `recall_timeline` | When were the most Ford vehicles recalled? |
| `forecast` | What can we say about Ford sales over the next two years? |
| `sql` | Which 5 Ford models appear in the most recall campaigns since 2020? |
| `document` | What does the attached document say about X? |
| `coverage` | What data is missing for Ford and GM sales? |
| `refused` / `unsupported` | Prompt injection, investment advice, off-topic questions |

### Where LangGraph is used

`backend/investigator/graph/runner.py` builds a `StateGraph`: **coordinator → sales → (filings ‖ quality) → join → validate**. It runs the deterministic builders, optional Groq agents in parallel branches, partial-failure handling and the final validation. Each model agent is a `langchain.agents.create_agent` tool loop, which runs on LangGraph.

### SQL agent

This is the general path. One model call plans a SELECT and, when the question is about something a company said, a filing text search. The summary is written from the returned rows and quotes, and discarded if it contains a figure that is not in them.

Follow-up messages such as "what about 2024?" are completed from the last three questions of the same chat before they are routed. Short patterns are handled by rules at no cost; a model is asked only when a message clearly depends on earlier turns and no rule fits. The answer shows how the message was understood.

For questions the fixed routes cannot answer. The model sees five curated views in an `analytics` schema (`sales_figures`, `annual_us_sales`, `recall_campaigns`, `recall_vehicles`, `documents`) and writes one SELECT. Application code then:

1. parses it with `sqlglot`: one statement, SELECT only, `analytics` views only, no risky functions;
2. runs it on a read-only connection as the `analytics_reader` database role (which can read only those views), with a 6 second timeout and a 100 row cap;
3. shows the result with the query under the table.

Chat-private documents are excluded by the views themselves. Sales figures carry their source reference, which is checked against the database, so each one (up to 10) becomes a finding that opens the source page. Other results, such as recall counts, are labelled as derived because their rows are not linked to a page. `SQL_AGENT=0` turns it off.

### Data model

The corpus lives in Postgres: `sources` and `source_versions` (hash-pinned files), `passages` (full-text), `source_tables` / `source_cells` (extracted sales tables with page and bounding box), `sales_observations`, `annual_sales`, `campaigns`, `dealer_notices`, and `agent_cache`. Chats, runs, messages and events have row-level security. Schema changes are Alembic revisions in `backend/alembic/versions` (raw SQL).

### Ingestion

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

Imports are idempotent: unchanged hashes are skipped. Each sales layout is verified by percent-change and total reconciliation checks before it is marked `verified`.

## Quick start

**Prerequisites:** Node 20+, Python 3.11+ with [uv](https://docs.astral.sh/uv/), a Supabase project (Postgres and auth), a free [Groq](https://console.groq.com) API key.

```bash
# 1. configure
cp .env.example .env          # fill in the values, see below
npm install
cd backend && uv sync

# 2. create the schema
uv run alembic upgrade head

# 3. add the corpus (see "The corpus" below), then import it
uv run python -m investigator.cli verify
uv run python -m investigator.cli import      # idempotent, ~10 minutes on a remote database

# 4. run (from the repo root)
powershell scripts/dev.ps1                    # FastAPI on :8000 and Next.js on :3000
```

Open http://localhost:3000, choose **Try as guest**, and ask a question.

| Variable | Purpose |
|---|---|
| `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Supabase client (browser-safe) |
| `DATABASE_URL` | Postgres pooler string. **Server side only.** |
| `GROQ_API` | Groq key. **Server side only.** |
| `GROQ_MODEL`, `GROQ_FALLBACK_MODEL`, `GROQ_THIRD_MODEL`, `GROQ_TPM` | Primary model (default `openai/gpt-oss-120b`), fallback (`openai/gpt-oss-20b`), third model for summaries and general questions (`qwen/qwen3.8-27b`), per-minute token budget |
| `CORPUS_DIR` | Where the documents live (`data/automaker-research`) |
| `BACKEND_URL` | FastAPI address (`http://127.0.0.1:8000`) |
| `INVESTIGATOR_MODE` | `auto` (default) or `deterministic` (tools only, no model) |
| `INGEST_ENABLED` | `0` disables document uploads |
| `SQL_AGENT` | `0` disables the SQL agent |

Secrets stay on the server. The browser never sees `DATABASE_URL` or `GROQ_API`.

### The corpus

The documents are **not** in this repository: they are other companies' publications and are large. `data/` is git-ignored except `data/automaker-research/manifest.json`, the list of shared documents with their sources and checksums. Documents attached to a single chat are recorded in `manifest.uploads.json`, which is never committed. To rebuild the corpus:

- `uv run python -m investigator.cli fetch` downloads the SEC filings and public sales releases, hash-verified against the manifest.
- Some Ford media pages return 403 to scripts. Download those PDFs by hand and put them in `data/automaker-research/`.
- Your own uploads cannot be re-downloaded: copy `data/automaker-research/` (including `manifest.uploads.json`) when moving to another machine.
- You can also add any PDF or HTML from the UI (**Add to corpus**), and the app records the company, type, period and date you give as *entered by you*, not as facts from the document.

## Guardrails

Input screening (length, control characters, prompt injection, investment advice), untrusted-document handling, claim validation (no causal wording without a cited cause), number checks on streamed text (every figure, year and quarter), per-agent tool and token budgets, read-only database access for tools and a database role limited to the analytics views for the SQL agent, corpus tables closed to the database API, JWT re-verification with ownership checks, per-user rate limits, and redaction of secrets in errors and logs. The full table of risk, control and test is in [`docs/guardrails.md`](docs/guardrails.md).

## Tests

```bash
cd backend && PYTHONUTF8=1 uv run pytest -q      # unit + integration (DB tests skip without DATABASE_URL)
npm test                                         # UI helper tests
npm run typecheck && npm run build
```

The acceptance table (`uv run python scripts/acceptance.py`) writes `docs/acceptance-results.md`.

## Project layout

```
app/  components/  lib/          Next.js UI, auth proxy and thin route handlers
backend/investigator/
  api/        FastAPI routes (investigations, sources, corpus, health)
  core/       config, auth, guardrails, rate limits
  graph/      planner + LangGraph runner
  agents/     model agents, claim validator, SQL agent
  domain/     answer builders, calculations, evidence ids, forecast
  tools/      typed read-only tools over the corpus
  services/   investigation service, summary streaming, agent cache
  ingest/     catalog, importers, fetcher, upload
  db/         connection, migrations wrapper
backend/alembic/                 schema revisions
docs/                            architecture, guardrails, ADRs, codebase audit, acceptance results, process flows
```

## Known limits

- **Groq free tier:** 8,000 tokens/minute and 100 requests/day on `gpt-oss-120b`. Agents run one at a time inside a token budget, results are cached, and the 20b model, then Qwen, take over when the first is exhausted. A general question costs about two requests. When both are limited you get the verified answer with a "partial" note.
- **Data window:** Ford quarterly U.S. totals run from Q3 2023 to Q3 2026. Earlier years rely on partial releases and 10-K annual tables. GM deliveries cover 2024 Q2 to 2025 Q3. The coverage page shows every gap.
- **Not established by the data:** lost sales caused by a delivery hold, dealer inventory, and causes that no document states. The app says so rather than guessing.
- Deleting a chat deletes its uploaded documents completely: files, manifest entries, extracted text and cached findings. If a file cannot be deleted the chat is kept so you can retry. A background sweeper (every 6 hours and at startup; `ORPHAN_SWEEP=0` turns it off, `uv run python -m investigator.cli purge-orphans --dry-run` previews it) removes leftovers of chats that no longer exist.
- Uploads are open to any signed-in user, and only the uploader can see an import's status. Set `INGEST_ENABLED=0` to turn them off.
- Chats created before the investigator (the older EconCompare chats) can no longer be opened; they show a notice and can be deleted.
- The open security findings are listed in [`docs/codebase-audit.md`](docs/codebase-audit.md).

## Tech

Next.js 16 · React 19 · Tailwind · FastAPI · LangGraph · LangChain · Groq · Supabase (Postgres, Auth, RLS) · Alembic · sqlglot · pdfplumber and pdfium · Playwright (screenshots) · pytest and Vitest
