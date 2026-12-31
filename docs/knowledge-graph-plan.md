# Plan: the Ford knowledge graph

## Context

The chatbot answers "how many" questions from tables and "what did they say" questions from filings. It cannot follow links, such as "Which suppliers' parts were recalled on models built in Kentucky?". The Ford data for this is downloaded (3,567 files, 628 MB, `data/ford-graph/`), but nothing is loaded. This plan turns it into a knowledge graph, lets the chatbot answer from it, and adds a page to explore it. It is built in two stages: a core of eight kinds of things first, the other six only if the core proves useful.

Your decisions: the explorer page is for everyone who is signed in; **the path an answer followed is for admins only**.

## Keeping the graph separate from the rest

The graph is **its own part inside the same backend**, not a second service. Four things keep it separate:

1. **Its own database area.** A Postgres schema called `kg` in the same Supabase database. It can be emptied and rebuilt without touching sales, recalls, filings or chats.
2. **Its own code folder.** `backend/investigator/kg/`. The rest of the app may call only `kg/service.py` (find, links, follow a path, answer). A test fails if other code reaches past it, or if the graph imports chatbot code.
3. **One-way links.** The graph may point to sales models and recalls. Nothing in the existing tables points to the graph.
4. **An on/off switch.** With `KNOWLEDGE_GRAPH=0` the chatbot works exactly as it does today. If the graph fails while on, the question goes to the general path.

```
Explorer page ──> /v1/graph/* ──┐
                                ├──> kg/service.py ──> Supabase, schema "kg"
Chatbot (direct call) ──────────┘                          └── reads sales, recalls, filings
```

The endpoints are only for the browser page, which cannot reach the database itself. The chatbot calls the graph code directly: calling its own backend over the network would add delay and one more thing that can fail.

A fully separate service (own server and address) makes sense when another team runs it or other apps use it. Neither is true here. Because of points 1 to 3, it could be moved out later without rewriting it.

**Storage: Supabase, not Neo4j.**

| | Supabase (chosen) | Neo4j |
|---|---|---|
| Sales figures and links in one query | Yes | No, copied or fetched separately |
| Existing sign-in, read-only role, checks | Reused | Built again |
| Extra service to run | None | One |
| Built-in graph viewer | No, so we build the page | Yes |

Our graph has thousands of links, not millions, so a dedicated graph database brings no needed speed. Because everything goes through `kg/service.py`, the storage can be swapped later without changing the chatbot or the page.

**Three endpoints**, for signed-in users:

| Endpoint | Returns |
|---|---|
| `GET /v1/graph/search?q=` | Things matching a name or spelling |
| `GET /v1/graph/entities/{id}` | One thing, its facts and link counts |
| `GET /v1/graph/entities/{id}/links?relation=&page=` | Its links, each with source and quote, a page at a time |

Two others were dropped. The list of kinds and links rarely changes, so the page includes it. The path an answer followed already arrives with the answer, for admins only (step 6).

## Ontology

### Stage 1: the core

**Things (8 kinds)**

| Kind | Example | From |
|---|---|---|
| Company | Ford, Dana, Magna (a supplier is a company with a "supplied" link) | Recall reports, supplier filings |
| Brand | Ford, Lincoln | Loaded |
| Model | F-150, Explorer | Loaded names plus NHTSA names |
| Plant | Kentucky Truck | vPIC, Wikipedia, EPA |
| Place | Louisville → Kentucky → United States | vPIC, recall reports |
| System | Power train, Back over prevention | NHTSA part categories |
| Recall | 24V-031 | NHTSA |
| Investigation | PE23-001 | NHTSA |

**Links**

| Link | Extra facts kept on it |
|---|---|
| Model *sold under* Brand; Brand *belongs to* Company | |
| Model *variant of* Model (F-150 → F-Series) | |
| Plant *builds* Model | model years, how many decoded vehicles show it |
| Company *operates* Plant; Plant, Company *located in* Place; Place *in* Place | |
| Recall *affects* Model | model years |
| Recall *concerns* System | |
| Company *supplied part in* Recall | part name, part number |
| Recall *caused by* Plant or Company | **only with the report's own words as quote** |
| Recall *follows* Recall | only when the text names the earlier number |
| Investigation *concerns* Model, System; Investigation *led to* Recall | dates |
| Model *has owner complaints about* System | number of complaints, crashes, fires, model years |
| Company *supplies* Company | share of its sales, year |
| Company *took over* Company | dates; needed to keep supplier names right |

### Stage 2: only if stage 1 improves answers

| Kind | Example | From | Links |
|---|---|---|---|
| Engine | 1.5L EcoBoost | vPIC, Wikipedia | Model *uses* Engine (model years) |
| Platform | C2, CD6 | Wikipedia | Model *built on* Platform (years) |
| Person | Jim Farley | Proxy statements, Wikidata | Person *held role at* Company (role, dates) |
| Event | 2023 UAW strike, Novelis fire | Filings, Wikipedia; reviewed by hand | Event *affected* Plant, Model or Company (dates) |
| Rule | A tariff order | Federal Register | Rule *applies to* Company, Place or System (dates) |
| Agency | GSA | USAspending | Agency *bought from* Company (amount per year) |

Stage 2 also adds Canadian recalls, service bulletins, subsidiaries and partners (Company *owns / partner of* Company), and Model *replaced by* Model.

### Design rules

1. **Model is the hub,** and links around it carry model years. A path through a model counts only when the years overlap. Without this, a 2015 recall would be linked to a plant that began building the model in 2021.
2. **"Built at" is not "caused by".** They are separate links and the wording of answers follows them.
3. **Sales stay in their tables.** NHTSA has F-150 while sales has only F-Series, so F-150's sales are never shown as if known.
4. **Every link has a source:** file, web address, date, place in the document and, where it is text, the quote.
5. **Complaints are not drawn one by one.** 21,140 complaints (2020 and newer models) get their own table; the graph holds counts. The 5,384 bulletins follow the same way in stage 2. (Correction: the 115,475 reported earlier counted rows, one per part involved. It is 86,684 complaints.)
6. **Names are never guessed.** A name without a reviewed match goes on a list, not into the graph.

## Build steps

### Stage 1

Each step is checked before the next. None uses Groq until the last.

**1. Tables.** Migration `0022` creates the schema `kg` with `entities` (id, kind, name, facts, links to `model_families` / `campaigns`), `aliases`, `links` (from, relation, to, years, dates, facts, source, quote), `sources`, `complaints`. Allowed kinds and links come from one file, `kg/ontology.py`, and a loader rejects anything else. Stage 2 adds kinds to that file, not new graph tables. Closed to `anon` and `authenticated` as migration 0010 does.

**2. Names.** `kg/reference/*.json`: models (94 NHTSA spellings → about 45 models), companies (204 supplier spellings; Joyson has at least four), plants ("Cuautitan" = "Cuautitlan", "Lorian" = "Lorain"). Built by rules, then read by me line by line. A takeover (Takata → Joyson) is a dated link, not a merge.

**3. Recalls, suppliers, investigations.** Read all 492 reports, latest version of each (198 have several). All 492 have a supplier block: 183 name Ford itself (kept as Ford) and 21 say "not reported" (kept unknown). Causes are sorted by wording into assembly, supplier, design, software or unknown. Every "caused by" link is read against its quote before loading. 51 investigations since 2018, 24 linked to a recall.

**4. Plants, places, complaints and supplier shares.** A plant is linked to a model year only when at least 3 decoded vehicles show it; the rest are listed for review. No VINs are stored. About a dozen suppliers state Ford's share of their sales; those figures are read by hand.

**5. Graph module and the three endpoints.** `kg/service.py` (the only way in: find by name, links, follow a path, answer), `kg/store.py` (the queries) and `api/routes_graph.py`. Queries are fixed and parameterised, with limits on steps and rows. Add `graph/...` to the allow-list in `app/api/inv/[...path]/route.ts`.

**6. Chatbot.**
   - New route `graph` in `graph/planner.py`, for questions that name or ask for a plant, supplier, place, system or investigation. Single-story recall and sales questions stay on their current routes.
   - `kg/ask.py` finds the named things, works out what is asked for, picks an allowed path from the ontology and runs it. Example: Kentucky → plants → models → recalls → suppliers. **No model is involved in finding the facts;** the summary model only words them and is checked as today.
   - When no path fits, the general agent takes over with four new views it may query: `recall_details`, `plant_models`, `complaints_by_model`, `supplier_customers` (each added to `ALLOWED`, `VIEW_HINTS`, `schema_index.BY_WORD`, `lookup.py`).
   - "As of" questions use only links with a source date on or before that date.
   - The path goes into the existing admin-only `understanding` data, which `investigation_service.py` already removes for everyone else before sending. It is never put in the live event stream or the saved events either. Everyone still sees the sources.

**7. Explorer page** (`/graph`, "Connections" in the sidebar). Search, then one thing in the middle with its links grouped by kind; click to move, back to return. Each link opens its source and quote. The same content is also a plain list, for keyboards and screen readers. Drawn with SVG, no new library, at most 40 links at once with "show more". The admin path view sits under an answer, in the existing "how this was understood" section (`understanding.tsx`).

**8. Does it help?** 15 questions with answers worked out by hand from the source files, run with the graph on and off. Results go in `docs/graph-evaluation.md`. This also gives the demo its before and after.

**Stop here and decide together.** Stage 2 starts only if the graph answers clearly more of the 15 questions correctly and none of the others worse.

### Stage 2

**9. The other six kinds,** plus Canadian recalls, bulletins and company ownership. Events are a reviewed list of roughly 20 to 40, each with a source passage. Contracts are summed per agency and year. A Canadian recall is linked to a U.S. one only when Ford's own recall number matches. The `graph` route and the 15 questions are extended to cover them.

## Main files

- New: `backend/investigator/kg/` (`ontology.py`, `names.py`, `load.py`, `parse_recalls.py`, `service.py`, `store.py`, `ask.py`, `reference/*.json`), `api/routes_graph.py`, migrations `0022` onwards, `app/(app)/graph/page.tsx`, `components/investigator/graph.tsx`, `docs/ontology.md`, an ADR.
- Changed: `cli.py` (`graph load`, `graph check`), `graph/planner.py`, `graph/runner.py`, `domain/builders.py`, `agents/sql_agent.py`, `agents/lookup.py`, `search/schema_index.py`, `evidence-drawer.tsx`, `understanding.tsx`, `app-shell.tsx`, README, CLAUDE.md, `docs/architecture.md`, `docs/guardrails.md`.
- Reused: `fetch_graph.Store` and `complaint_rows`, `db.reader()`, the evidence id format, `summary.keep_checked`, `unverified_numbers()`.

## Limits

- Database is 261 MB of the free 500 MB. Expected growth is under 60 MB; size is measured after each step and loading stops at 420 MB.
- Complaints are unverified: answers say "owners reported" and note that counts are not adjusted for how many were sold.
- "Why did sales change" reasons (`domain/links.py`) stay as they are. Using events there is a later step.
- Fuel economy is missing while its site is down. GM is not in the graph yet.
- Not part of this plan: committing (your call), and the nine old empty "purge-race" chats, which stay unless you say to delete them.

## Verification

- **`graph check`:** every link joins two existing things of allowed kinds and has a source; every recall reaches a model or is on the exceptions list; counts match the source files; unmatched names are listed.
- **Read by hand:** 20 random recall reports against the PDF, every "caused by" link, and one plant per current model against Wikipedia.
- **Separation:** the import test above; the full backend suite also passes with `KNOWLEDGE_GRAPH=0`; emptying and reloading `kg` leaves every other table's row count unchanged.
- **Tests:** report parsing, name matching, year overlap, path choice, "as of" dates, table privileges, search limits, and that a non-admin never receives a path (response, live stream and saved events).
- **Full checks:** backend suite in parallel groups, ruff, `npm test`, typecheck, build, `check_repo.py`. Explorer checked in the browser in light, dark, reduced motion and keyboard only.
- **Facts for the 15 questions** are checked without Groq. Live written answers need about 12 requests (3 questions, with and without the graph). Your last limit is already used up, so I will ask before running them.
