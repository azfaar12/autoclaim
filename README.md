# Ford & GM Sales, Quality and Earnings Investigator

Ask about U.S. sales changes, NHTSA recalls / dealer delivery holds, and what SEC filings say. Answers are cited to source rows/pages, calculations are shown, and unsupported causal claims are labelled as such.

Next.js 16 (UI + auth proxy) → FastAPI (`backend/`, LangGraph + Groq) → Supabase Postgres. Reuses the original UI shell, Supabase auth and tokens. Older EconCompare chats still open (`conversations.kind = 'econ'`).

## Setup
1. `.env` (see `.env.example`): `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `GROQ_API` (the backend also accepts `GROQ_API_KEY`), `GROQ_MODEL` (default `openai/gpt-oss-120b`), `DATABASE_URL` (Postgres/pooler, server-side only), `CORPUS_DIR=data/automaker-research`, `BACKEND_URL=http://127.0.0.1:8000`.
2. Frontend deps: `npm install`. Backend deps: `cd backend && uv sync`.
3. Migrations (Alembic, raw-SQL revisions in `backend/alembic/versions`): `cd backend && uv run alembic upgrade head` (or `uv run python -m investigator.cli migrate`; `--status` shows current/history). An existing database that already has the 0001-0003 schema must be stamped once: `uv run alembic stamp 0003`, then `upgrade head`. New change = `uv run alembic revision -m "what changed"` and edit `upgrade()/downgrade()`.
4. Fetch extra releases (optional, hash-verified): `uv run python -m investigator.cli fetch`. Verify and import the corpus: `uv run python -m investigator.cli verify` then `... import` (idempotent: unchanged hashes are skipped; `--force`, `--only <file>`). `... coverage` prints counts and gaps. Full import takes ~10 minutes against a remote DB.
5. Run: `powershell scripts/dev.ps1` (or `uv run uvicorn investigator.main:app` in `backend/` and `npm run dev`). Sign in (guest works), open a new chat.

`INVESTIGATOR_MODE=deterministic` disables model agents (tools only); default `auto` uses Groq when a key is set. `GROQ_FALLBACK_MODEL` (default `openai/gpt-oss-20b`) is used when the primary model is rate limited; `GROQ_TPM` (default 8000) sets the per-minute token budget.

## Tests
- `cd backend && PYTHONUTF8=1 uv run pytest -q` (unit, integration;  DB-backed ones skip without `DATABASE_URL`). Acceptance table: `uv run python scripts/acceptance.py` → `docs/acceptance-results.md` (`--live` adds model agents).
- `npm test`, `npm run typecheck`, `npm run build`.

## Reviewer walkthrough
Ask the starter questions in order: Ford Q2→Q3 (A/B), GM peer (D), F-Series delivery hold (C), Bolt accrual (E), cutoff 2025-10-01 (F), “exactly how many sales did the hold cost?” (G: refused as not established). Click `[n]` to open the source page with the cell highlighted; **Corpus & coverage** lists verified tables, gaps (2023 Q2/Q3 Ford PDFs were unretrievable; GM FY2021 10-K absent; no dealer inventory data).

## Known limits
- Groq free tier: 8,000 tokens/minute and **100 requests/day for `openai/gpt-oss-120b`**. Agents run one at a time within a token budget with reasoning effort low (~3k tokens per agent), results are cached (`agent_cache`), and the second model takes over when the first is exhausted. When both are limited the deterministic, tool-verified answer is returned with a "partial" note. A paid Groq tier removes this.
- **Data window:** the corpus holds 13 Ford quarterly U.S. totals (Q3 2023 to Q3 2026), not 5 years: earlier releases were blocked (403) or image-only. GM has two quarters of tables. The forecast refuses below 12 quarters and says so.
- Ford 2023 HTML exhibits are image slides (narrative only). GM brand/total residuals include discontinued models and are shown, not hidden.
- Importer role separation (`investigator_importer`) is defined in SQL but only enforced if the importer connects with that role; the dev connection uses the project owner.
- Visual/mobile/dark-mode review of the new UI was not performed in a browser here; typecheck, build and API-level end-to-end tests were.
