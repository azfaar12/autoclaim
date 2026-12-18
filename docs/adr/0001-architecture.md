# ADR 0001: Python backend, thin Next.js proxy

- **Decision:** FastAPI + LangChain/LangGraph (Groq `openai/gpt-oss-120b`) is the only writer of investigator turns. Next.js authenticates the browser session, forwards the access token and streams SSE through unbuffered.
- **Why:** PDF table extraction, reconciliation and tool code are Python-native; one writer removes dual-write races. Secrets (Groq, DB) never reach the browser.
- **Consequences:** FastAPI re-verifies the Supabase JWT (ES256 via JWKS) and conversation ownership; Next.js is not trusted as an identity source.

# ADR 0002: Deterministic numbers, model-assisted research

- Sales numbers, ranking, residuals, dates and delivery-hold facts come from typed tools over verified tables; no model produces a figure shown as measured.
- Model agents (Sales/Filings/Quality) run only on routes that need narrative research (delivery hold, Bolt, cutoff). Their claims pass an application-code validator: cited evidence must come from this run's tool results, quoted figures must appear in cited text, causal wording is downgraded when the source states no cause.
- Groq cannot combine tool calling with JSON mode, so each agent is a tool loop followed by a constrained extraction call. Free-tier TPM limits (8,000) produce partial results with a visible status rather than failures.

# ADR 0003: Evidence ids and publication cutoffs

- Evidence id: `ev:{file}@{sha12}.{parser}:{locator}`; saved answers snapshot their evidence so re-imports never change history.
- Cutoff: publication date known and <= cutoff (inclusive); undated sources are excluded from cutoff answers.
- Table cells keep `value` / `none_reported` ("-") / `not_meaningful` ("N/A") distinct; zero is never missing.

# ADR 0004: Import safety

- Import is atomic per source version keyed by (content hash, parser version); a failed file rolls back and the previous version stays current. Sales tables are served only when `review_status='verified'` (golden-checked against rendered pages).
- Corpus tables (public sources included) are closed to the database API for `anon` and `authenticated` (migration 0010, see ADR 0007); only the backend reads them. Run tables are owner-only through RLS. The importer grants target the `investigator_importer` role; this environment connects through the pooler as the project owner, so role separation is a deployment step (see README).

# ADR 0005: Alembic with raw-SQL revisions

- Schema changes are Alembic revisions (`backend/alembic/versions`), each executing plain SQL so RLS policies stay readable; there are no ORM models. The base schema is revision `0001`; `0002`/`0003` hold the investigator tables; `0004` adds `agent_cache`.
- The hosted database predates Alembic, so it is stamped at `0003` once. `0001` has a deliberately blocked downgrade (it holds user conversations).
- `supabase/migrations/*.sql` remain as reference copies; `backend/alembic/sql/` is the source Alembic executes.

# ADR 0006: Forecast method

- The "next two years" answer is a computed estimate (`domain/forecast.py`): trailing four-quarter growth, same-quarter-last-year base, growth fading by half each year, bands from a rolling-origin backtest of the same method (never narrowing with the horizon, floor 4%).
- It refuses with fewer than 12 contiguous quarters. Claims are labelled `projection`, never `measured`; the caveat (not guidance, not advice) is part of the headline.
- The model only writes the explanatory summary; every number it may mention must already exist in the verified payload (`unverified_numbers`, tightened in ADR 0007).

# ADR 0007: Backend-only corpus, least-privilege SQL agent, strict number check

- **Corpus closed to the database API.** The corpus tables had `using (true)` read policies, so any session, including a guest, could read every chat's private documents with the public key. Migration 0010 revokes `anon` and `authenticated` access to all of them and drops those policies. The backend (which bypasses RLS) is the only reader. Any new corpus table must be revoked the same way.
- **SQL agent as its own role.** Migration 0011 creates `analytics_reader`, which can read only the `analytics` views. `run_sql` switches to it for every query (`set local role`), so a validator bypass still cannot reach other tables. The validator also allow-lists typed functions, not only unnamed ones.
- **Strict number check.** `unverified_numbers` compares every figure (to the precision shown), spelled-out amounts, years and quarters with the verified payload and the question. Only whole numbers up to 10 with no unit pass as counts. A mismatch discards the summary and the verified text is shown.
- **Why:** each of these closes a gap found in `docs/codebase-audit.md`; none changes what a correct answer looks like.

# ADR 0008: Split manifest and linked SQL findings

- `manifest.json` lists the shared corpus and is tracked in git, so a fresh clone knows what to fetch and can verify checksums. Chat attachments are recorded in `manifest.uploads.json`, which is never committed because it names chats and files.
- General (SQL) answers ask for each sales figure's `evidence_id`; ids are checked against `sales_observations` before use, hidden from the table, and turned into up to 10 `measured` findings that open the source page. Recall and annual-total views have no per-row source, so those results stay labelled as derived.
