# Knowledge graph: final audit

31 Dec 2026. An independent review of `docs/knowledge-graph-audit.md` (findings KG-01 to KG-17 and risks R1 to R4). Each finding was checked against the code, the live Neo4j graph and the downloaded source files, using read-only queries only. No code was changed for this review.

Verdicts: **Confirmed**, **Valid but overstated**, **Partially correct**, **False positive**, **Insufficient evidence**. 12 findings are confirmed and 5 are overstated or only partly right; none is a false positive. Three problems the audit missed are listed as N1 to N3.

## 1. Verdict on each finding

| ID | Verdict | Audit severity | Revised | What was checked |
|---|---|---|---|---|
| KG-01 | Confirmed | High | **High** | `runner.sales` replaces a failed graph answer with `sources=["figures","words"], search_after_figures=True` and keeps the cutoff. `sql_agent.figures(ctx, conn, question)` takes no cutoff. The filing search returns "skipped" when the figures fail. This breaks rule 6. |
| KG-02 | Confirmed | High | **High** | RQ22004 in Neo4j: opened 2022-08-08, linked to 23V162 on 2023-03-10, closed 2023-03-24. The query returns `i.closed` unconditionally. The recall filter's `EXISTS` ignores `known_on` while the displayed list checks it. The source is the first link of any date. |
| KG-03 | Confirmed | High | **Medium** | 22 of 71 FOLLOWS links cite a source published after the link's date. The loader dates a link found only in the PDF with the recall's receipt date but cites the latest PDF. The relationship itself is very likely true; the citation's date is what's wrong. Other link types are clean (0 of 82 cause, 0 of 469 supplier, 0 of 22 investigation-to-recall). |
| KG-04 | Partially correct | High | **Medium** (High once new reports are loaded) | The rule `\bsupplier` plus a 20-entry exception list (`not_the_supplier`) is as described, so new or amended reports can create false blame. But all 8 current quotes that contain a negation still genuinely blame the supplier ("…were not detected in supplier manufacturing…"), so no present instance was found. The audit's "82 manually reviewed links" is inaccurate: only the 20 exceptions were reviewed. |
| KG-05 | Confirmed | High | **High** | There are 128 outside suppliers in the graph. `WANTED["company"]` stops at 60, and the headline counts the rows ("60 outside suppliers"). That is a wrong figure shown as measured, against rule 1's intent. The same applies to the cause, model, plant and system groupings once a result passes 60. |
| KG-06 | Confirmed | High | **Medium** | `complaint_rows` skips a missing archive silently, and `cmd_fetch` returns `None` (exit 0) for the graph. It is still a manual, owner-run step whose dry-run report prints the counts, so a shrink is visible to someone who looks, but nothing stops the load. |
| KG-07 | Partially correct | High | **Medium** | Real: other processes cache availability for 30 seconds (`SEEN_FOR_S`), so the API can read during delete and rewrite; and `write_neo4j` clears "loading" before `graph check` runs. Overstated: a recovery copy and refusing answers that span two generations are more than this needs, because `graph load` rebuilds from the downloaded files by design (ADR 0019). |
| KG-08 | Confirmed | Medium | **Low** | Reproduced with real data: 21V090 covers the F-550 for 2020–21, and Ohio Assembly built it in 2019 and 2021. For 2019–2020 every pair of year sets overlaps but no single year is in all three. It needs a plant filter plus model years together, which is rare. |
| KG-09 | Confirmed | Medium | **Medium** | Every BUILDS link cites `vpic/batch-000.json`, and every complaint count cites `complaints/2020-2024.zip`, whatever the actual inputs. Both sources have no publication date (see N1). |
| KG-10 | Confirmed | Medium | **Low** | NHTSA's field list: ODINO, the value counted, "may be repeated for multiple components", and the VIN is truncated to 11 characters. So "seen on N vehicles" means N complaints. A wording fix. |
| KG-11 | Partially correct | Medium | **Low** | The collision is real only for answers from model-written Cypher (`found_from` uses the title as locator; `distinct` drops a sourced copy after an unsourced one). Template answers give every finding its own evidence id (checked on 5 templates). |
| KG-12 | Confirmed | Medium | **Medium** | `_run` keeps earlier results when a later model call fails, and `find` caches whatever was merged, so a half-answered question is replayed as complete. `ModelCallLimitMiddleware(run_limit=5, exit_behavior="end")` ends a run the same silent way. A two-part Super Duty question already used 4 of the 5 calls. |
| KG-13 | Valid but overstated | Medium | **Low** | `cache.get`/`put` in `graph_agent.find` are not guarded, and `read_only` is not restored in `finally`. But a failing cache means Postgres is failing, and then most of the app is failing anyway. |
| KG-14 | Valid but overstated | Medium | **Low** | All three routes open `db.reader()` and never use it. In practice Postgres being down breaks sign-in and the rest of the app too. The useful part is turning a Neo4j error after the availability check into 503 instead of 500. |
| KG-15 | Confirmed | Medium | **Low** | Enter picks `hits[at]` after Escape, after a failed search, or before the new query's results arrive. The user sees the wrong item and can search again, so the harm is small. |
| KG-16 | Confirmed | Low | **Low** | An empty model, plant or system grouping falls into the "companies or plants named as the cause" wording. |
| KG-17 | Confirmed | Low | **Low** (minor) | `dependencies=[Depends(_on)]` runs before `current_user`, so a signed-out caller can get 503 before 401. It only reveals whether the feature is on, and the Next.js proxy signs callers in first. |

## 2. Shared root causes

- **A. Cutoffs check event dates, not source dates (KG-01, 02, 03, N1).** The templates filter on when something happened (a recall's receipt, an investigation's opening), while rule 6 is about documents published by the cutoff. One fix covers all four: each link carries the date it was knowable, `max(event date, source publication date)`; every cutoff filter, `EXISTS` clause and returned field checks it; and fallbacks reuse the planner's cutoff policy (`sources_for`).
- **B. A page treated as the total (KG-05, 16).** Count the full group before applying the row limit.
- **C. Provenance too coarse (KG-09, 10, N1).** One source stands in for many inputs.
- **D. Publishing a rebuild (KG-06, 07).** Inputs are not checked before deleting, and the graph is marked ready before it is validated.
- **E. Agent run state (KG-11, 12, 13, N2).** Partial or failed work is treated as finished, or lost.
- **F. The explorer's routes (KG-14, 17).** Both are in `routes_graph.py` and fit in one small change.

## 3. Missed by the audit

**N1 · Complaint and plant answers cite undated documents (Medium, confirmed).**
- In Neo4j, the complaint archive source and the vPIC batch source both have `published = None`. Rule 6 says undated documents are excluded from "as of" answers.
- The plant template is already refused with a cutoff, but the complaints template runs with one and cites the undated archive.
- **Fix:** give both sources their download or release date from the manifest; with a cutoff, refuse complaint answers whose source is dated after it, or has no date.

**N2 · The summary sees only the first 12 findings, so the second part of a two-tool answer can be lost (Medium, confirmed).**
- `merge` keeps up to 16 findings in tool order; `summary.facts_text` sends the summary only the first 12 (`claims[:12]`). So the second tool's findings are the ones cut.
- This explains a wrong Escape summary seen in testing: 8 supplier findings plus 7 investigations means the last 3 investigations were cut, including RQ21-002, one of the 2 that led to recalls. The summary then miscounted the investigations without a recall.
- **Fix:** share the 12 between the tools' answers, or send each part's headline and its first findings.

**N3 · The graph cache ignores chats with private documents (Low, rule wording).**
- CLAUDE.md says chats with private documents bypass `agent_cache`. `graph_agent.find` caches regardless; the SQL-agent path checks (`runner._has_private_documents`).
- No leak is possible, since graph data never includes private documents, but the code and the documented rule disagree.
- **Fix:** skip the cache for such chats, or reword the rule to say it covers cached findings that can quote private documents.

## 4. Prioritised actionable list

1. **KG-01 (High):** the graph fallback must reuse `planner.sources_for(None, cutoff)` (filings only with a cutoff) and must not make the search wait for figures. Test the unavailable, refused and nothing-found cases with a cutoff, expecting zero SQL calls.
2. **KG-05 (High):** add a distinct-supplier count (and one per grouping) to `TOTALS` using the same conditions; the headline states the total, plus "showing 60" when cut. Test with 59, 60 and 61.
3. **KG-02, KG-03, N1 (High and Medium), root cause A:** return `closed` only when it is on or before the cutoff; filter the recall `EXISTS` by `known_on`; choose a source dated on or before the cutoff. In the loader, set a FOLLOWS link's `known_on` to `max(receipt, PDF date)`. Date the complaint and vPIC sources.
4. **N2 (Medium):** balance the findings the summary sees across the tools.
5. **KG-12 (Medium):** do not cache when a run ended by error or by the call limit; add a gap note to the partial answer. Test: one tool succeeds, then the model fails; asking again calls the model again.
6. **KG-04 (Medium, before the next data refresh):** list new or changed CAUSED_BY links in `graph load --dry-run`, and accept them only through a reviewed list kept beside `not_the_supplier`. Test a negated sentence.
7. **KG-07 and KG-06 (Medium):**
   - clear "loading" only after `graph check` passes;
   - check availability fresh for each answer, or shorten the 30-second cache, while a load can run;
   - stop the load when a required archive is missing, and make `cmd_fetch` return an error status when a download fails.
8. **KG-09 (Medium):** cite the archive or vPIC batch that actually supplied each count or plant link, or a manifest covering all of them.
9. **Low, batched:** KG-08 (one year shared by all three sets), KG-10 (wording "complaints"), KG-11 (a locator per row for model-written queries), KG-13 (cache errors handled without failing the answer), KG-14 and KG-17 (one `routes_graph.py` change), KG-15 (tie selection to the current query), KG-16 (wording), N3.

## 5. Uncertain, not actionable yet

- **R1 · Deleting every node except Meta.** Fine for a dedicated AuraDB instance, which this is. It only matters if the database is ever shared.
- **R2 · Alias rollout order.** Real but closed for now: the graph was rebuilt with the `aliases` and `spellings` properties on 31 Dec 2026. A deployment must run `graph load` before or with the new code. Storing a schema version in Meta would make a mismatch show up as "unavailable" instead of empty lookups.
- **R3 · Complaint dates.** The loader prefers DATEA (date added) over LDATE (date received) for a field named `received`; NHTSA's field list confirms the difference. DATEA is never earlier than LDATE, so with a cutoff this errs on the safe side. It is a naming fix, not a correctness one.
- **R4 · Model-written rows with an unrelated real source id.** Possible in principle; not observed. It would need a test with real model output.

## 6. On the proposed fixes

- **Keep:** KG-01, KG-02, KG-05, KG-12 and KG-16 as proposed. They are small and fix the cause.
- **Simplify:**
  - KG-03: dating each link with the max date covers it; the earliest supporting version of each report is not needed.
  - KG-04: a reviewed list beside the existing exception list, not a review of every PDF revision.
  - KG-07: no recovery copy and no check for answers spanning two loads; the downloaded files are the backup.
  - KG-09: a manifest reference is enough if tracking each batch is too heavy.
- **Don't do:**
  - KG-11's separate store for real source excerpts. The template path is already correct; only the model-written Cypher path needs row locators.
  - KG-15's out-of-order response handling. The existing abort on each new search already handles it.
