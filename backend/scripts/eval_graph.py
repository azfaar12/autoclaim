"""Does the knowledge graph answer correctly? 15 questions whose answers are worked out from the downloaded files with code that shares nothing with the graph.

    uv run python scripts/eval_graph.py            # each question through the tool the agent should pick, with fixed arguments: no model requests
    uv run python scripts/eval_graph.py --ask 5    # the first 5 through the graph agent itself, which picks the tools (about 2 to 4 requests each);
                                                   # its tool calls are compared with the expected ones (--start 15 for the tool-call questions)
"""
from __future__ import annotations
import argparse, collections, json, os, re, sys, time, zipfile

from investigator.core.config import REPO_ROOT
from investigator.db import connection as db
from investigator.agents import factory as ag, graph_agent
from investigator.services import cache
from investigator.kg.load import pdf_text

ROOT = REPO_ROOT / "data" / "ford-graph"
MANIFEST = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
FILES = MANIFEST.get("files", MANIFEST)
os.environ["KNOWLEDGE_GRAPH"] = "1"                     # the graph is off by default
KENTUCKY = {"F-250", "F-350", "F-450", "F-550", "EXPEDITION", "NAVIGATOR", "ESCAPE", "CORSAIR"}      # from Wikipedia's plant pages: Kentucky Truck and Louisville Assembly, model years 2020 and later


def raw():
    recs = {}
    for p in sorted((ROOT / "recalls").glob("*.json")):
        recs[p.stem] = json.loads(p.read_text(encoding="utf-8"))["results"][0]["recalls"][0]
    latest = {}
    items = FILES.items() if isinstance(FILES, dict) else ((f["name"], f) for f in FILES)
    for name, m in items:
        if "RCLRPT" in name.upper():
            latest[m["campno"]] = max(latest.get(m["campno"], ("", "")), (m.get("loaded") or "", name))
    texts = {n: " ".join(pdf_text(ROOT / f).split()) for n, (_, f) in latest.items()}
    return recs, texts


def maker(text: str) -> str:
    """The words after 'Component Manufacturer ... Name', up to the address."""
    m = re.search(r"Component Manufacturer.{0,400}?Name ?:(.{2,90}?)(?:Address|Part 573)", text)
    return m.group(1).strip() if m else ""


def expected():
    recs, texts = raw()
    makers = {n: maker(t).lower() for n, t in texts.items()}
    prods = {n: {(p["productModel"].upper(), int(p["productYear"])) for p in r["associatedProducts"] if p.get("type") == "Vehicle" and str(p["productYear"]).isdigit()} for n, r in recs.items()}
    comps = {n: {c["name"].upper() for c in r.get("components") or []} for n, r in recs.items()}
    day = {n: r["reportReceivedDate"][:10] for n, r in recs.items()}
    has = lambda n, *names: any(m in names for m, _ in prods[n])
    count = lambda f: sum(1 for n in recs if f(n))
    magna = lambda n: makers[n].startswith("magna")
    f150 = ("F-150", "F-150 HYBRID")
    with zipfile.ZipFile(ROOT / "investigations/FLAT_INV.zip") as z:
        inv = [x.split("\t") for x in z.read("FLAT_INV.txt").decode("latin-1").splitlines()]
    esc = {x[0] for x in inv if len(x) > 10 and x[1] == "FORD" and x[2].startswith("ESCAPE") and x[6][:4] >= "2018"}
    seen: dict[str, set] = collections.defaultdict(set)
    brakes: dict[str, set] = collections.defaultdict(set)
    for f in sorted((ROOT / "complaints").glob("*.zip")):
        with zipfile.ZipFile(f) as z:
            for name in z.namelist():
                with z.open(name) as fh:
                    for line in fh:
                        if b"EXPLORER" not in line and b"SERVICE BRAKES" not in line and b"PARKING BRAKE" not in line:
                            continue
                        x = line.decode("latin-1").split("\t")
                        if len(x) > 11 and x[3] in ("FORD", "LINCOLN") and x[5].isdigit() and 2020 <= int(x[5]) <= 2030:
                            if x[4].startswith("EXPLORER"):
                                seen["all"].add(x[1]); seen[x[11].split(":")[0]].add(x[1])
                            if x[11].startswith(("SERVICE BRAKES", "PARKING BRAKE")):
                                brakes[x[4]].add(x[1])
    lincoln24 = [n for n, r in recs.items() if day[n] >= "2024" and any(p["productMake"] == "LINCOLN" and p.get("type") == "Vehicle" for p in r["associatedProducts"])]
    return [
        ("How many recalls involve Magna?", [str(count(magna))]),
        ("Which suppliers' parts were recalled on models built in Kentucky?", ["Magna", None]),
        ("Where is the Ford Bronco built?", ["Michigan Assembly Plant", "Wayne"]),
        ("Which models are built in Mexico?", ["Bronco Sport", "Maverick", "Mustang Mach-E"]),
        ("What do owners complain about most on the Explorer?", [f"{len(seen['all']):,}", f"{len(seen['POWER TRAIN']):,}", "Power train"]),
        ("Which models have the most complaints about brakes?", [f"{len(set().union(*brakes.values())):,}", "F-150"]),
        ("Which investigations led to recalls of the Escape?", [f"{len(esc)} investigations"]),
        ("Which suppliers depend most on Ford?", ["Dana", "32%"]),
        ("Who took over Takata?", ["Joyson", "2018"]),
        ("Which recalls followed up 22V859?", ["25V467"]),
        ("Which recalls were caused by the Kansas City Assembly Plant?", ["22V621"]),
        ("Who supplied the part in recall 24V954?", ["Samsung SDI"] if "samsung" in makers["24V954000"] else ["?"]),
        ("How many recalls about air bags involve Joyson parts?", [str(count(lambda n: "joyson" in makers[n] and "AIR BAGS" in comps[n]))]),
        ("Which suppliers had parts in Lincoln recalls since 2024?", [f"{len(lincoln24)} recalls"]),
        ("Which F-150 recalls involve parts from Nexteer?", [str(count(lambda n: "nexteer" in makers[n] and has(n, *f150)))]),
    ], {"kentucky_magna": count(lambda n: magna(n) and any(m.replace(" SD", "").split(" HYBRID")[0].split(" PHEV")[0] in KENTUCKY and y >= 2015 for m, y in prods[n]))}


# The tool and arguments the agent should use for each question, in the same order (names as the question gives them; the tools look them up).
CALLS = [
    ("list_recalls", {"suppliers": ["Magna"]}),
    ("recall_suppliers", {"plants_or_places": ["Kentucky"]}),
    ("plants_and_models", {"models": ["Bronco"]}),
    ("plants_and_models", {"plants_or_places": ["Mexico"]}),
    ("complaints", {"count_by": "system", "models": ["Explorer"]}),
    ("complaints", {"count_by": "model", "systems": ["brakes"]}),
    ("investigations", {"models": ["Escape"]}),
    ("supplier_ties", {"kind": "share_of_sales"}),
    ("supplier_ties", {"kind": "takeover", "companies": ["Takata"]}),
    ("follow_up_recalls", {"recall_numbers": ["22V859"]}),
    ("recall_blame", {"blamed_kind": "plant", "blamed": ["Kansas City Assembly Plant"]}),
    ("recall_suppliers", {"recall_numbers": ["24V954"]}),
    ("list_recalls", {"systems": ["air bags"], "suppliers": ["Joyson"]}),
    ("recall_suppliers", {"models": ["Lincoln"], "from_date": "2024-01-01"}),
    ("list_recalls", {"models": ["F-150"], "suppliers": ["Nexteer"]}),
]


# More questions, checked only by the tool calls the agent makes (the questions that went wrong before). Names as the question gives them.
SUPER_DUTY = ["F-250", "F-350", "F-450", "F-550", "F-600"]
MORE_CALLS = [
    ("Which suppliers did Ford's reports blame for F-150 recalls?", [("recall_blame", {"models": ["F-150"]})]),
    ("Which plant builds the Super Duty trucks, and what do owners complain about most on them?",
     [("plants_and_models", {"models": SUPER_DUTY}), ("complaints", {"models": SUPER_DUTY})]),
    ("Which suppliers had parts in Escape recalls, and which NHTSA investigations of the Escape led to recalls?",
     [("recall_suppliers", {"models": ["Escape"]}), ("investigations", {"models": ["Escape"]})]),
    ("Which models built at the Kentucky Truck Plant have the most owner complaints about the engine?",
     [("complaints", {"count_by": "model", "plants_or_places": ["Kentucky Truck Plant"], "systems": ["engine"]})]),
    ("Which engines is the F-150 offered with?", [("engines", {"models": ["F-150"]})]),
    ("Which recalls cover vehicles with the 2.7L EcoBoost?", [("list_recalls", {"engines": ["2.7L EcoBoost"]})]),
    ("Which Ford plants did the 2023 UAW strike hit?", [("events", {"events": ["UAW strike"]})]),
    ("What events affected the Dearborn Truck Plant?", [("events", {"affected": ["Dearborn Truck Plant"]})]),
    ("Which rules changed the auto tariffs of Proclamation 10908?", [("rules", {"rules": ["Proclamation 10908"]})]),
    ("Which tariff rules set terms for imports from Japan?", [("rules", {"countries": ["Japan"]})]),
]
DEFAULTS = {"list_recalls": {"count_by": "none"}, "complaints": {"count_by": "system"}, "recall_blame": {"blamed_kind": "supplier"}, "supplier_ties": {"kind": "share_of_sales"}}


def signature(c, tool: str, args: dict) -> tuple:
    """A tool call with its names looked up, so ["Super Duty" trucks by name] and the same trucks by id compare equal."""
    a = {**DEFAULTS.get(tool, {}), **{k: v for k, v in args.items() if v not in (None, "", [])}}
    out = []
    for k, v in sorted(a.items()):
        kinds = graph_agent.FILTERS[k][0] if k in graph_agent.FILTERS else (("plant",) if a.get("blamed_kind") == "plant" else ("company",)) if k == "blamed" else None
        if kinds:
            ids, bad = graph_agent.graph.resolve(c, v, kinds)
            v = sorted(ids) + [f"unclear: {b[:40]}" for b in bad]
        out.append((k, json.dumps(v, default=str)))
    return tool, tuple(out)


def calls_right(c, got: list[dict], want: list[tuple]) -> tuple[bool, str]:
    """Whether the agent's tool calls (those that gave an answer) are the expected ones, in any order."""
    have = sorted(signature(c, x["tool"], x["args"]) for x in got)
    need = sorted(signature(c, t, a) for t, a in want)
    if have == need:
        return True, ""
    say = lambda xs: "; ".join(f"{t}({', '.join(f'{k}={v}' for k, v in a)})" for t, a in xs)
    return False, f"called {say(have) or 'nothing'}\n         expected {say(need)}"


def by_agent(c, q: str) -> dict | None:
    """The graph agent's answer, with the cache left out so the model really chooses."""
    cache.get, cache.put = (lambda *a, **k: None), (lambda *a, **k: None)
    ctx = ag.RunContext(db.connect)
    ctx.use_model, ctx.deadline = True, time.monotonic() + 120
    got = graph_agent.find(ctx, c, q)
    note = ctx.understanding.get("graph_agent", {})
    print("         tools: " + ", ".join(s["tool"] for s in note.get("steps", [])) + f"; {ctx.llm_calls} requests")
    return got, note.get("calls", [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ask", type=int, default=0, help="run N questions through the graph agent (model requests) and check its tool calls too")
    ap.add_argument("--start", type=int, default=0, help="with --ask: the first question to ask (the 15 answer questions, then the tool-call questions)")
    opts = ap.parse_args()
    n, start = opts.ask, opts.start
    want, more = expected()
    assert len(CALLS) == len(want)
    questions = [(q, facts, [call]) for (q, facts), call in zip(want, CALLS)] + [(q, None, calls) for q, calls in MORE_CALLS]
    picked = list(enumerate(questions))[start:start + n] if n else list(enumerate(questions))
    ok = 0
    with db.connect() as c:
        for k, (i, (q, facts, calls)) in enumerate(picked):
            if n and k:
                time.sleep(40)                                  # Groq's free tier: 8,000 tokens a minute, about two graph requests
            if n:
                r, made = by_agent(c, q)
                fine, why = calls_right(c, made, calls)
            else:
                parts = [graph_agent._template(c, t, a, None) for t, a in calls]
                r, fine, why = (parts[0] if len(parts) == 1 else graph_agent.merge(q, {"found": [p for p in parts if p], "queries": []})), all(parts), "a call found nothing"
            if facts is None:
                missing = [] if r else ["an answer"]
            else:
                said = json.dumps([r["headline"], r["tables"], [f["text"] for f in r["findings"]]], ensure_ascii=False, default=str) if r else ""
                facts = [str(more["kentucky_magna"]) if f is None else f for f in facts]
                missing = [f for f in facts if not re.search(rf"(?<![\d,]){re.escape(f)}(?![\d])", r["headline"] if r and f[0].isdigit() and len(f) < 8 and "%" not in f and "V" not in f else said)]
            right = not missing and fine
            ok += right
            print(("right  " if right else "WRONG  ") + q + (f"\n         expected {', '.join(facts)}" if facts else "") + (f"; missing {missing}" if missing else "")
                  + ("" if fine else f"\n         tool calls: {why}") + "\n         " + (r["headline"] if r else "nothing found"))
    print(f"\n{ok} of {len(picked)} right")
    return 0 if ok == len(picked) else 1


if __name__ == "__main__":
    sys.exit(main())
