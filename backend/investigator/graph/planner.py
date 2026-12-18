"""Question planner: rule-based routing of a question to a route/company/cutoff (no model needed)."""
from __future__ import annotations
import re, time
from dataclasses import dataclass, field
from datetime import date

from investigator.core.guardrails import screen_question



@dataclass
class Plan:
    route: str                       # ford_sequential | ford_models | gm_peer | bolt | delivery_hold | cutoff_sales | lost_sales | forecast | coverage | sql | unsupported | refused
    company: str | None = None
    cutoff: date | None = None
    needs: list[str] = field(default_factory=list)   # agents involved
    clarification: str | None = None
    window_years: int | None = None


MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}


def parse_cutoff(text: str) -> date | None:
    m = re.search(r"as of\s+(\w+)\s+(\d{1,2}),?\s+(20\d\d)", text, re.I)
    if m and m.group(1).lower() in MONTHS:
        return date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    return None


WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}


def _window_years(q: str) -> int:
    m = re.search(r"(?:last|past|previous)\s+(\d+|one|two|three|four|five|six|seven|ten)\s+years?", q)
    if not m:
        return 5
    v = m.group(1)
    return max(1, min(10, int(v) if v.isdigit() else WORDS[v]))


# Canned answers cover one story each. A question that names anything outside it goes to the general path instead.
OTHER_MODELS = re.compile(r"\b(maverick|mustang|mach-?e|bronco|escape|explorer|expedition|ranger|edge|transit|lightning|navigator|aviator|corsair|nautilus|ecosport|e-series|"
                          r"equinox|silverado|sierra|tahoe|suburban|yukon|traverse|trax|corvette|blazer|malibu|camaro|colorado|canyon|escalade|lyriq|hummer)\b")
OTHER_SUBJECTS = re.compile(r"\b(hybrids?|electric\w*|electrified|evs?|suvs?|cars|trucks|revenue|profit\w*|margins?|tariffs?|warrant\w+|risks?|wholesales?|prices?|pricing|inventor\w+|"
                            r"lincoln|buick|gmc|cadillac|chevrolet|chevy)\b")
BEST_SELLER = re.compile(r"sold the most|most (units|popular)|best.?sell|top.?sell|sold more|outsold")


def _outside(q: str) -> bool:
    return bool(OTHER_MODELS.search(q) or OTHER_SUBJECTS.search(q) or BEST_SELLER.search(q))


def _outside_q3_2025(q: str) -> bool:
    """True when the question is about something other than the Q2 to Q3 2025 comparison the canned sales answers report."""
    quarters = set(re.findall(r"\bq([1-4])\b", q))
    years = set(re.findall(r"\b(20\d\d)\b", q))
    return _outside(q) or bool(quarters - {"2", "3"}) or bool(years - {"2025"}) or bool(re.search(r"first quarter|fourth quarter", q))


ON_TOPIC = re.compile(r"maverick|bronco|escape|explorer|expedition|ranger|transit|mach-?e|lightning|equinox|sierra|tahoe|hybrid|electric vehicle|\bevs?\b|tariff|warrant|\bford|\bgm\b|general motors|chevrolet|chevy|lincoln|buick|gmc|cadillac|f[- ]?150|f[- ]?series|silverado|mustang|bolt|recall|sales|sold|deliver|filing|10-?[kq]|earnings|nhtsa|dealer|vehicle|truck|revenue|wholesale|quarter|campaign")


ANALYTIC = re.compile(r"\bsince\b|\btop\b|\baverage\b|\bavg\b|\bper (year|quarter|model|month)\b|\bby (year|quarter|model|make|month|brand)\b|\brank|\bhighest|\blowest|\bbest\b|\bworst|\bhow many\b|\bcompare|\bvs\b|\bversus\b|\blist\b|\btotal")
STARTER_MARKERS = re.compile(r"q[1-4] 20\d\d|bolt|\bhold\b|sequential|contribut|offset|three model")


def plan(question: str, state: dict | None = None) -> Plan:
    scr = screen_question(question)
    if not scr.ok:
        return Plan("refused", clarification=scr.message, needs=[scr.category])
    question = scr.text
    q = question.lower()
    state = state or {}
    docs = bool(state.get("has_documents"))                                   # this chat has documents attached
    if docs and re.search(r"attached|uploaded|this (document|file|report|pdf)|the (document|file|pdf)|annual report|the report", q):
        return Plan("document", None, None, [])
    cut = parse_cutoff(question) or (date.fromisoformat(state["cutoff"]) if state.get("cutoff") else None)
    ym = re.search(r"\b(20[0-2]\d)\b", q)
    if ym and (int(ym.group(1)) <= 2022 or (int(ym.group(1)) == 2023 and not re.search(r"\bq[1-4]\b|quarter|half|month", q))) and re.search(r"ford|f[- ]?series|f[- ]?150", q) and re.search(r"sales|sold|success|issues?|problems?|recalls?|defects?", q) and not _outside(q) and len(set(re.findall(r"\b20\d\d\b", q))) == 1 \
            and not re.search(r"\bcompare|\bchang|between|\bvs\b|versus", q) and not re.search(r"\bsince\b|\btop\b|\baverage|\bper\b|\bby\b|rank|how many", q):
        return Plan("year_review", "ford", cut, ["quality"], window_years=int(ym.group(1)))   # window_years carries the calendar year here
    if re.search(r"\bwhy\b|reason|cause|explain|what happened", q) and re.search(r"ford", q) and re.search(r"q3 2025|third quarter|545,522|612,095|sequential|decline|fell|fewer", q) and not _outside_q3_2025(q):
        return Plan("delivery_hold", "ford", cut, ["sales", "quality", "filings"])
    if re.search(r"exactly how many|how many .*(lost|lose)", q) and re.search(r"f[- ]?series|nine|program|hold", q):
        return Plan("lost_sales", "ford", cut, ["quality"])
    if re.search(r"do you have|is .* available|coverage|which (periods|documents)|missing|not in the corpus|what data|data gaps?|gaps? in", q) and "bolt" not in q:
        return Plan("coverage", None, cut, [])
    if re.search(r"\b(next|coming|following|upcoming)\s+(\d+|one|two|three|four|five|few)\s+years?\b|\bforecast|\boutlook\b|\bproject(ion|ed)?\b|\bfuture of\b|\bpredict", q) and re.search(r"ford|sales", q) and not _outside(q):
        return Plan("forecast", "ford", cut, ["sales", "filings"], window_years=_window_years(q))
    if re.search(r"\brecall", q) and re.search(r"ford|lincoln|\bgm\b|general motors|chevrolet|chevy|buick|gmc|cadillac", q) \
            and re.search(r"\bwhen\b|which (year|month)|\bmost\b|peak|highest|largest|biggest|record|worst|trend|over time|by year|each year|per year|how many", q) and "bolt" not in q and not OTHER_MODELS.search(q) and not re.search(r"\bsince\b|\btop\b|\baverage|\bavg\b|\bmodels?\b|\bcompare|\brank|\bcomponents?\b|\bparts?\b|\bsystems?\b|\bdefects?\b|\bproblems?\b", q):
        co = "gm" if re.search(r"\bgm\b|general motors|chevrolet|chevy|buick|gmc|cadillac", q) and "ford" not in q else "ford"
        return Plan("recall_timeline", co, cut, ["quality"])
    if ANALYTIC.search(q) and ON_TOPIC.search(q) and not STARTER_MARKERS.search(q):     # ad hoc aggregation questions go to the SQL agent
        return Plan("sql", cutoff=cut)
    if "bolt" in q and re.search(r"accru|reimburs|recall|\blg\b|cost|charge|receivable|10-?k|battery", q):
        return Plan("bolt", "gm", cut, ["filings", "quality"])
    if cut and re.search(r"ford|sales", q) and not _outside(q):
        return Plan("cutoff_sales", "ford", cut, ["sales", "filings"])
    if re.search(r"delivery hold|stop[- ]sale|\bhold\b", q) and re.search(r"f[- ]?series|f[- ]?150|decline|ford", q) and not _outside_q3_2025(q):
        return Plan("delivery_hold", "ford", cut, ["sales", "quality", "filings"])
    if re.search(r"which .*(model|line)s?|three model|contribut|offset", q) and re.search(r"declin|fell|fall|drop|fewer|contribut|offset", q) and "gm" not in q and not _outside_q3_2025(q):
        return Plan("ford_models", "ford", cut, ["sales"])
    if re.search(r"\bgm\b|general motors|deliveries", q) and re.search(r"fall|fell|drop|declin", q) and not _outside_q3_2025(q):
        return Plan("gm_peer", "gm", cut, ["sales"])
    if re.search(r"ford", q) and re.search(r"sell fewer|sold less|declin|fell|drop|q3|q2", q) and not _outside_q3_2025(q):
        return Plan("ford_sequential", "ford", cut, ["sales"])
    if docs:
        return Plan("document", None, None, [])
    return Plan("sql", cutoff=cut) if ON_TOPIC.search(q) else Plan("unsupported")
