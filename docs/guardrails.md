# Guardrails: risk, control, test

| Risk | Control (code) | Test |
|---|---|---|
| Empty / oversized / control-character input | `core/guardrails.screen_question` normalises, caps at 1,000 chars; Pydantic + Next.js zod also cap | `tests/unit/test_guardrails.py::test_normalisation_and_limits` |
| Prompt injection or secret / prompt extraction in the question | Regex screen in `graph/planner.plan` → route `refused`; no tool or model is called | `test_injection_and_secret_requests_refused_before_any_tool`, `integration/test_guardrails_db.py` |
| Investment advice / price targets | Same screen → refusal with a safe alternative | `test_investment_advice_refused` |
| Off-topic question | Planner `unsupported` route lists what can be asked | acceptance question I |
| Instructions hidden in source documents | `neutralize_obj` removes instruction-like spans from every tool result handed to an agent; agent system prompts state tool text is data | `test_planted_instruction_in_document_is_neutralised_for_agents` |
| Model invents numbers or evidence | Agent claims must cite evidence ids seen in this run, quoted figures must appear in cited text, causal wording downgraded without a cited cause (`validate_claims`); headline numbers come only from typed tools | `integration/test_agents.py` |
| Model-written summary adds figures | `unverified_numbers` checks every figure (to the precision shown: 7% for 7.1, 1.99 million for 1,995,912), spelled-out amounts, years and quarters against the verified payload and the question; only whole numbers up to 10 with no unit pass as counts; a mismatch discards the summary | `test_summary_number_check`, streaming tests |
| Forecast presented as fact | Claim status `projection`, mandatory caveat, never `measured` | forecast tests |
| SQL agent reads outside the analytics views | `validate_sql` (one `SELECT`, allow-listed views and functions) and, as a second layer, the connection switches to the `analytics_reader` role, which can read only the `analytics` views | `integration/test_db_privileges.py`, `test_sql_agent_db.py` |
| Signed-in user or guest reads corpus tables through the database API | Migration 0010 revokes `anon` and `authenticated` access to every corpus table and drops their read policies | `integration/test_db_privileges.py` |
| SQL injection / writes from tools | Parameterised queries, pydantic tool args (campno regex, enums), tools run on a **read-only** transaction | `test_tools_connection_is_read_only`, `test_tool_args_validated_and_campno_pattern` |
| Runaway cost / loops | Per-agent tool-call cap (8), recursion limit, run deadline, hourly per-user limit, one in-flight run per chat | `test_stream_persists_before_done_and_dedupes` |
| Cross-user access | FastAPI re-verifies the Supabase JWT (ES256/JWKS) and conversation ownership; RLS on private tables | `test_other_user_cannot_use_conversation`, live RLS checks |
| Path traversal / arbitrary file read | Source endpoints take a source id; files resolved from the DB + manifest and checked to stay inside the corpus dir; allow-listed proxy paths in Next | `test_api_requires_valid_token_and_exposes_no_paths` |
| Malicious HTML source rendered in browser | Served with `Content-Security-Policy: sandbox`, `nosniff` | manual |
| Secret leakage in errors/logs/payloads | `redact()` on stored errors; `core/logs.py` redacts every log line and traceback; clients get generic messages; no keys in payloads | `test_redaction`, `unit/test_logs.py` |
| Another user reads an import's status | `job_status` answers only the uploader; anyone else gets the same reply as for an unknown file | `unit/test_manifest_split.py` |
| A new chat's upload deleted by the orphan sweeper | Manifest read before the chat list; files younger than an hour are kept | `integration/test_purge.py` |
| Unsafe publisher link rendered | Only `https:` links are rendered | `tests/safe-https.test.ts` |
| Clickjacking / sniffing / API explorer exposure | Security headers middleware, docs and OpenAPI disabled, CORS not enabled (only Next.js calls the backend) | `test_security_headers_and_no_docs` |
