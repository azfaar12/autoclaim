# Plan: move the knowledge graph to Neo4j AuraDB Free, and feed it from RSS

Not implemented yet. Decisions still open are listed at the end.

## Context

The knowledge graph lives in the Postgres schema `kg`: 807 things, 3,173 links, 2,748 aliases, 1,016 sources and 21,140 complaints, about 21 MB. It's off unless `KNOWLEDGE_GRAPH=1`. It is reloaded in full by `graph load` from `data/ford-graph`.

Two needs motivate the move:
1. **A real graph database:** multi-step paths in Cypher, a visual browser, and LangChain's graph tools.
2. **Daily growth:** news articles from RSS feeds, extracted into the graph automatically, with sources and quotes.

**Choice: Neo4j AuraDB Free.**
- **Why Neo4j:** a property graph (facts such as years, quote and source sit on each link), Cypher, a built-in browser, and the best LangChain support (`langchain-neo4j`: `Neo4jGraph`, `LLMGraphTransformer`).
- **Why the free tier:** it needs no card, and our size fits well inside its node and link caps.
- **Upgrade path:** paid Aura, or self-hosted Community (GPLv3), with no code change.

## Part 1: move the graph

> **Done, 30 Dec 2026** (ADR 0019). Differences from this part as written: AuraDB Free has one admin user, so there is no separate loader and
> read-only user (reads run in read transactions and model-written Cypher is checked by `kg/cypher_check.py`); the loader deletes and rewrites
> everything rather than merging (no `--replace` or `graph export`); and a Text2Cypher fallback
> (`agents/graph_agent.py`) answers graph questions no fixed path fits. The Postgres `kg` copy was later dropped (migration 0025, owner's decision). Part 2 (RSS) is not started.

### Connection and secrets

- **Settings:** `NEO4J_URI`, `NEO4J_USERNAME` and `NEO4J_PASSWORD` in `.env`, with placeholders in `.env.example`. They are server-only, like `DATABASE_URL` (CLAUDE.md rule 3), and `core/logs.py` redaction gains the `neo4j+s://` URI form.
- **Two users:** one for loading, and a read-only one for the chatbot and the Connections page.
- **Inactivity:** AuraDB Free pauses an instance after a period without use. `kg/service.py` reports "the graph is unavailable" and the question goes to the general path, as it does today when the graph fails.

### Model in Neo4j

- **Nodes:** one label per kind from `kg/ontology.py` (`Company`, `Model`, `Plant`, `Place`, `System`, `Recall`, `Investigation`, `Brand`), plus `Source` and `Alias`. Each has a stable `id` (today's entity id), `name` and `facts`.
- **Links:** one relationship type per ontology relation (`BUILDS`, `AFFECTS`, `SUPPLIED_PART_IN`, `CAUSED_BY` …), with properties `years`, `dates`, `quote`, `source_id`, `source_type` (`nhtsa`, `sec`, `wikipedia`, `news` …), `status` (`reviewed`, `proposed`) and `confidence`.
- **Constraints and indexes:** a unique `id` per label, plus a full-text index on names and aliases for search.
- **Complaints:** stay as counts on `HAS_COMPLAINTS_ABOUT` links (design rule 5 of the ontology). The 21,140 rows stay in Postgres.
- **Links back to the chatbot's data:** ids into `model_families` and `campaigns` stay as node properties, and joins with sales or recalls happen in Python.

### Code

- **The only big change:** `kg/store.py` rewritten in Cypher with the `neo4j` Python driver, using parameterised queries and the same step and row limits as today.
- **Unchanged:** `kg/service.py`'s interface, so the chatbot, `routes_graph.py` and the Connections page stay as they are.
- **Load:** `kg/load.py` upserts with `MERGE` on `id` in place of the full replace, so news links survive a reload. `graph load --replace` keeps a full rebuild for the reviewed sources.
- **Checks:** `graph check` is ported to Cypher (every link has a source and joins allowed kinds, every recall reaches a model).
- **The rule stays:** `kg/` imports no chatbot code, and other code imports only `kg/service.py`. Tests enforce both.

### The four graph views the SQL agent uses

`recall_details`, `plant_models`, `complaints_by_model` and `supplier_customers` are **dropped** (decided). A new migration drops the views. Their names leave `ALLOWED`, `VIEW_HINTS`, `schema_index.BY_WORD` and `lookup.py`, and `graph.VIEWS` and `hidden_views()` go. Questions about plants, suppliers and complaints are answered only by the graph route. When the graph is off or unreachable, they get the general path without those views, and the answer says the data isn't available.

### Moving the data

1. **Export:** `graph export` writes `kg` from Postgres to Neo4j in batches (`UNWIND` + `MERGE`), from 1,000 rows at a time.
2. **Compare:** counts by kind and relation must match, and the 15 questions of `scripts/eval_graph.py` must give the same answers on both.
3. **Switch:** `GRAPH_STORE=neo4j|postgres` selects the store. Postgres stays the default until the comparison passes.
4. **The `kg` schema:** kept until the comparison passes. Then see *Still open*.

## Part 2: articles from RSS feeds

```
feeds → fetch → dedupe → extract text → relevant? → names → links (1 request) → check → review → Neo4j
```

1. **Fetch.**
   - **When:** a backend job every 6 hours, beside the existing sweeper, with `feedparser`. `ETag` and `Last-Modified` make unchanged feeds free.
   - **Which feeds** (decided), listed in `kg/reference/feeds.json`:
     - Ford and GM newsrooms;
     - NHTSA press releases;
     - trade press (such as Automotive News, Electrek, InsideEVs);
     - wire news filtered to Ford and GM (such as Reuters autos).
   - **Feeds that block scripts:** some Ford pages return 403 to scripts. Those are recorded as failed feeds, not retried in a loop.
   - **Copyright:** trade press and wire news are copyrighted, so only the link, the date and short quotes are kept.
2. **Dedupe and store.**
   - **The key:** the canonical URL plus a content hash.
   - **Where:** each article becomes a row in `sources` with `source_type = news_article`, its publication date (for "as of" questions) and its URL. A failed article is recorded and retried next run.
3. **Extract text** with `trafilatura`. For copyrighted news, the full text is used for processing only. What's kept is the link, the date and the short quotes behind links.
4. **Relevance, locally and free:** an article must name a known Ford or GM thing (aliases via `kg/names.py`) or pass a bge-small similarity threshold. Others stop here.
5. **Names, locally:**
   - **Known names:** matched to reviewed aliases.
   - **New names:** found by a local model (GLiNER), then sent to the review list, never into the graph ("names are never guessed").
6. **Links with `LLMGraphTransformer`** (`langchain-neo4j`):
   - **Model:** see *The model for articles* below. gpt-oss-120b is never used.
   - **Constraints:** `allowed_nodes` and `allowed_relationships` come from `kg/ontology.py`, with `strict_mode=True`, and the prompt asks for the exact sentence behind each link.
   - **Cost:** one request per article, most relevant and newest first. Article text is untrusted (rule 2).
7. **Checks in code:**
   - **The quote:** it must appear word for word in the article.
   - **The things:** both ends must be known.
   - **The kinds:** the relation must be allowed between them.
   - **"Caused by":** needs causal wording in the quote.
   - **On failure:** the link is dropped.
8. **Reported, not established.**
   - **Labelling:** news links get `source_type = news` and are worded "reported by … on …".
   - **Official sources win:** they never replace links from NHTSA, SEC or other reviewed sources.
   - **Corroboration:** two independent articles raise `confidence`.
9. **No review step** (decided): every link that passes the checks in step 7 goes into the graph, marked `source_type = news`, `status = reported`. Nothing waits for approval. Brand-new things found in an article still only go to the name list (step 5), because names are never guessed, so a link needs both ends to be known things. An admin list of the last run's news links, with their quotes, lets a wrong one be removed (`status = rejected`, kept so it isn't re-added).
10. **Record each run:** feeds read, articles new, kept and dropped, links proposed and accepted, and requests used. The record goes in `ingestion_runs`, and the run then calls `graph check`.

### The model for articles: never gpt-oss-120b

Article extraction must not use the chatbot's 120b allowance. Groq counts requests per model, so a different model has its own daily allowance.

- **The model:** `RSS_MODEL`, by default `qwen/qwen3.8-27b`. It's the chatbot's third choice and rarely used. `gpt-oss-20b` is the second option.
- **Structured output:** Qwen doesn't use Groq's JSON-schema mode here, so `LLMGraphTransformer` runs with its prompt-based mode (`ignore_tool_usage=True`), and the code checks in step 7 catch bad output. One check, with no live request: confirm the transformer's output parses with this model.
- **A reserve for the chatbot:** the job reads Groq's remaining count for that model from `groq_limits` (filled from response headers today). It stops when fewer than `RSS_RESERVE` (default 30) remain, so the chatbot's fallback still works. There is no fixed article cap: the model's own allowance, less the reserve, is the limit.
- **When the allowance is used up:** remaining articles stay queued, `status = pending`, and are processed at the next run. Nothing falls back to 120b.
- **A local model, later:** a model run on this machine (for example through Ollama) would cost no Groq requests, but on a CPU it takes about a minute per article. It's left as an option, not part of this plan.
- **To check before building:** Groq's current per-model free limits for Qwen and gpt-oss-20b, on its limits page. Only 120b's are recorded in `groq_limits` so far.

## Files

- **New:** `kg/neo4j_store.py` (or a rewrite of `store.py`), `kg/rss.py` (fetch, dedupe, extract, relevance), `kg/extract.py` (names, `LLMGraphTransformer`, checks), `kg/reference/feeds.json`, `api/routes_graph_review.py` and an admin review list, an ADR "The knowledge graph moves to Neo4j".
- **Changed:** `kg/load.py` (`MERGE` upserts), `kg/service.py` (store switch, unavailable handling), `cli.py` (`graph export`, `graph rss`), `core/logs.py`, `.env.example`, `pyproject.toml` (`neo4j`, `langchain-neo4j`, `feedparser`, `trafilatura`, `gliner`), `docs/ontology.md`, `docs/architecture.md`, `CLAUDE.md`.

## Verification

- **Moving the data:** node and link counts match per kind, `graph check` passes on Neo4j, and `eval_graph.py` gives the same 15 answers on both stores.
- **Separation:** the full backend suite passes with `KNOWLEDGE_GRAPH=0`, and with Neo4j unreachable (the general path answers).
- **RSS, with saved feed and article files and no network:**
  - a repeated article is skipped;
  - an irrelevant article costs no request;
  - a link whose quote isn't in the article is dropped;
  - an unknown name goes to review;
  - a news link never overwrites an NHTSA link;
  - the job stops at the reserve, and never calls gpt-oss-120b;
  - a rejected link isn't added again.
- **Security:** the Neo4j credentials never appear in logs, events or the browser, and the chatbot's user can't write.
- **Full checks:** ruff, the backend suite, `npm test`, typecheck, build, `check_repo.py`, and the Connections page in the browser in light and dark.
- **Live:** one RSS run of about 5 articles, about 5 requests on the articles model (not 120b), asked before running.

## Cleanup

Code left unused by this move is deleted at the end, with the rest of the unused code listed in `sql-agent-plan.md` (*Cleanup*).

## Decisions

1. The four graph views the SQL agent reads are dropped.
2. Feeds: Ford and GM newsrooms, NHTSA press releases, trade press, and wire news filtered to Ford and GM.
3. Articles never use gpt-oss-120b: a separate Groq model with its own allowance, keeping a reserve for the chatbot.
4. Every news link that passes the code checks is accepted without review, marked as reported.

## Still open

