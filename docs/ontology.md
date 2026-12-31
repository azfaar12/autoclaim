# What the knowledge graph holds

The graph links Ford's models, plants, suppliers and recalls, so a question can follow several links at once ("Which suppliers' parts were recalled on models built in Kentucky?"). It lives in Neo4j AuraDB Free and in its own folder (`backend/investigator/kg/`). `ontology.py` is the list the loader enforces: anything else is refused.

## Things

| Kind | How many | From |
|---|---|---|
| Company | 140 | Ford's recall reports, supplier annual reports, the events below |
| Brand | 2 | Ford, Lincoln |
| Model | 45 | NHTSA's names, matched to the sales models where the two mean the same thing |
| Plant | 18 | NHTSA's vehicle number decoder, Wikipedia |
| Place | 42 | Plant addresses, supplier countries, where events happened, countries rules name |
| Vehicle system | 24 | NHTSA's part categories, merged |
| Recall | 492 | NHTSA, January 2021 onwards |
| Investigation | 51 | NHTSA, opened 2018 onwards |
| Engine | 28 | Engine families (`reference/engines.json`), matched to NHTSA's vehicle number decoder |
| Event | 9 | Strikes, supplier fires, shortages, the 2020 shutdowns, tariff costs, a joint venture's end (`reference/events.json`), from Ford's 8-K filings and Wikipedia |
| Rule | 17 | Federal Register: the tariffs on automobiles, parts, aluminum and steel since 2025, the deals for the United Kingdom, Japan and South Korea, the 2024 clean vehicle credit regulations (`reference/rules.json`) |

21,140 owner complaints (model years 2020 and later) are kept in their own table and counted in the graph.

## Links

| Link | Kept with it |
|---|---|
| Model *is sold under* Brand; Brand *belongs to* Company; Model *is part of* Model | |
| Plant *builds* Model | model years, vehicles that show it |
| Company *operates* Plant; Plant or Company *is located in* Place; Place *is in* Place | |
| Recall *affects* Model | model years |
| Recall *concerns* System | |
| Company *supplied a part in* Recall | part names and numbers |
| Recall *names as its cause* Plant or Company | the report's own words |
| Recall *follows up* Recall | the sentence that names the earlier one, when there is one |
| Investigation *looks into* Model, *concerns* System, *led to* or *reviewed* Recall | dates |
| Model *has complaints about* System | complaints, crashes, fires, per model year |
| Company *supplies* Company | share of its sales, per year |
| Company *took over* Company | date |
| Model *is offered with* Engine | model years, decoded vehicle number patterns |
| Recall *covers vehicles with* Engine | the summary sentence that names the engine (reviewed list) |
| Event *affected* Company, Plant or Model; *involved* Company; *happened in* Place | the source's own words, start and end dates |
| Rule *changes* or *carries out* Rule; Rule *sets terms for imports from* Place | the rule's own words |

## Rules

- **Model years must overlap.** A plant counts for a recall only when it built that model in a recalled model year.
- **"Built at" is not "caused by".** A supplier or plant is a cause only when Ford's report says so. The 82 links are a reviewed list (`reference/caused_by.json`, `suppliers` and `plants`), each read against the report's cause text, which is its quote; no word in the text decides it. Reports that are still open, or that blame an unnamed sub-supplier, are listed with the reason. A report received after `reviewed_through` is printed by the loader for review, not linked.
- **A plant needs three vehicles.** Plants come from the vehicle numbers owners entered in complaints. A plant, model and year seen on fewer than three vehicles is left out, and so is a number that does not fit the model entered. No vehicle numbers are stored.
- **Sales stay in the sales tables.** Ford reports sales for the F-Series, not the F-150, so the F-150 has no sales model.
- **Names are never guessed.** Spellings come from the reviewed lists in `kg/reference/` (countries included: `countries.json`, which also lists the North Korea slip in some reports). An unknown one is left out and printed by the loader. One-off facts live there too: a plant whose owners' model name means another model (`owners_mean`), the page a variant's link cites, and takeovers (`takeovers.json`, with a quote).
- **Every link has a source** with its file, address and date.
- **Engines come from the decoder.** A decoded vehicle number belongs to the first engine family whose fields all match (size, cylinders, turbo, fuel, hybrid, the decoder's engine name). The fields are only what the decoder gives. One that matches none takes the family of the numbers with the same model, model year and engine code (the eighth character), when they all agree; otherwise it is left out and reported. A brand name (EcoBoost, Power Stroke, Coyote) needs a quote the loader finds in its source (`named_by`); other families are named by size and what the decoder gives ("2.5L I4"). Battery-electric models have no engine. Recall-to-engine links are a reviewed list (`reference/recall_engines.json`) with the summary's own sentence, which the loader checks; later recalls are reported.
- **Events and rules quote their sources.** The loader refuses a quote that is not in the file. An event link counts as known from its source's own date; a source with no date (Wikipedia) gives none, so an "as of" question leaves it out (rule 6). Links from Ford's own filings are marked `by_company` and shown as Ford's account. A proclamation's signing date is read from its own text.

## In Neo4j

- **Things:** `(:Entity:<Kind>)`, for example `(:Entity:Recall)`, with `id`, `kind`, `name`, `campno`, `sales_family` and `facts` (the full facts as JSON text). Every fact with a plain value (text, number, true or false, date, or a list of those) is also a property of its own, dates as Neo4j dates; maps such as `by_year` stay in `facts` only.
- **Links:** one relationship type per relation, in capitals (`BUILDS`, `SUPPLIED_PART_IN`, `CAUSED_BY`, …). Each carries `source_id`, `years`, `valid_from`, `valid_to`, `known_on`, `quote`, `locator` and `facts`, plus every plain fact as its own property (`complaints`, `vehicles_seen`, `share_of_its_sales_pct`, `by_company`, …) and `first_part`. Sources carry `by_company` for the company's own filings.
- **Sources and spellings:** `(:Source)`. Every entity carries its spellings as two lists in the same order: `aliases` (lower case, matched with `any(a IN e.aliases WHERE a CONTAINS …)`) and `spellings` (as written, to show which one matched). The 807 entities need no index.
- **Complaints:** `(:Complaint)` with `model_id`, `model_year`, `received`, `systems`, `crash`, `fire`, `injured` and `deaths`, linked by `ABOUT_MODEL` and `ABOUT_SYSTEM`. The complaint text stays in Postgres; no query reads it.
- **Bookkeeping:** one `(:Meta {id: 'graph'})` node says whether a load is running and when the last one finished. While a load runs the chatbot does not use the graph.
- **Size:** about 25,700 nodes and 53,400 relationships. The free tier allows 200,000 and 400,000; the loader refuses anything above 180,000 and 360,000.

**Answering.** The graph agent (`agents/graph_agent.py`) picks its tools: eleven templates that take names and look them up (list recalls, also by engine; suppliers with parts in recalls, who the reports blame, plants and models, complaints, investigations, follow-up recalls, supplier ties, engines, events, rules; queries in `store_neo4j.py`, wording in `answers.py`) and, last, `get_schema`, `find` (names to ids) and `graph_query`, one model-written Cypher query. The database plans that query first and refuses anything but a read without `LOAD CSV` or procedure calls; then it runs in a read transaction with a 10-second timeout and at most 50 rows. AuraDB Free has a single admin user, so these stand in for a read-only user. With a cutoff only the templates are offered. AuraDB Free pauses after a few days without use; the graph is then unavailable, and the general path answers until the instance is resumed in the Aura console.

## Loading

```bash
cd backend
uv run python -m investigator.cli fetch --graph          # download (resumes)
uv run python -m investigator.cli graph load --dry-run   # read the files and report, without writing
uv run python -m investigator.cli graph load             # replace the graph in Neo4j, then check it
uv run python -m investigator.cli graph check            # what must hold
uv run python scripts/eval_graph.py                      # 15 questions checked against the source files
```

Loading touches no other table, and needs no model. The graph is off by default. Set `KNOWLEDGE_GRAPH=1` in `.env` and restart both servers to use it.

## Not covered

GM, recalls before 2021, fuel economy (its site was down), service bulletins, people, complaints counted by engine, events no source links to Ford, and rules other than tariffs and the clean vehicle credit (no fuel economy or emissions standards).
