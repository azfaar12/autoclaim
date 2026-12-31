"""The knowledge graph without a database: reading reports, names and questions, the ontology, and keeping it apart from the rest."""
import ast
import re
from pathlib import Path
import pytest
from investigator.kg import answers, load, names, ontology, parse_recalls, service, store_neo4j

ROOT = Path(__file__).resolve().parents[2] / "investigator"
OLD = """Part 573 Safety Recall Report 24V-999
Description of the
Noncompliance : The bolt may be loose.
Description of the Cause : The supplier's tool was worn.
Identification of Any Warning
Component Manufacturer
Name : Robert Bosch LLC
Address : 38000 Hills Tech Drive
Farmington Hills Michigan 48331
Country : United States
Chronology :
On May 1, 2024, an issue was found.
"""


@pytest.fixture(autouse=True)
def _graph_on(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_GRAPH", "1")               # off by default


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield from (f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            yield from (a.name for a in node.names)


# ---------------- kept apart ----------------
def test_the_rest_of_the_app_uses_only_the_graphs_service():
    bad = [f"{p.relative_to(ROOT)}: {i}" for p in ROOT.rglob("*.py") if p.parent.name != "kg" and p.name != "cli.py" for i in _imports(p) if i.startswith("investigator.kg") and not i.startswith("investigator.kg.service")]
    assert bad == []


def test_the_graph_uses_no_chatbot_code():
    bad = [f"{p.name}: {i}" for p in (ROOT / "kg").glob("*.py") for i in _imports(p) if re.match(r"investigator\.(?!kg|ingest\.fetch_graph|ingest\b)", i)]
    assert bad == []


def test_switched_off_the_graph_answers_nothing(monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_GRAPH", raising=False)
    assert not service.enabled() and not service.available()   # off is the default
    monkeypatch.setenv("KNOWLEDGE_GRAPH", "0")
    assert not service.available()


def test_the_sql_agent_no_longer_reads_the_graph():
    from investigator.tools import sql_tools
    assert not {"recall_details", "plant_models", "complaints_by_model", "supplier_customers"} & set(sql_tools.views())


# ---------------- ontology and names ----------------
def test_links_outside_the_ontology_are_refused():
    ontology.check("builds", "plant", "model")
    for bad in (("builds", "model", "plant"), ("invented", "plant", "model")):
        with pytest.raises(ValueError):
            ontology.check(*bad)
    g = load.Graph()
    with pytest.raises(ValueError):
        g.add("person", "x", "Someone")


def test_reference_lists_hold_no_spelling_twice():
    for ref in ("companies", "models", "plants", "systems"):
        names._table(ref)                                    # raises when one spelling stands for two things


def test_known_spellings_are_one_thing_and_unknown_ones_are_listed():
    n = names.Names()
    assert {n.find("companies", s) for s in ("JOYSON SAFETY SYSTEMS ACQUISITION LLC", "Joyson Safety Systems", "Joyson")} == {"joyson-safety-systems"}
    assert n.find("companies", "TK Holdings") == "takata"        # taken over, not the same company
    assert n.find("companies", "Nobody Inc") is None and n.unmatched == {"companies": {"Nobody Inc": 1}}
    assert n.find("systems", "UNKNOWN OR OTHER") is None and "systems" not in n.unmatched


def test_a_family_name_never_carries_sales_down_to_one_model():
    m = names.reference("models")
    assert m["f-series"]["sales_family"] and "sales_family" not in m["f-150"]


# ---------------- reports ----------------
def test_a_report_is_read_across_line_breaks():
    r = parse_recalls.parse(OLD, "24V999000")
    assert r.supplier == "Robert Bosch LLC" and r.supplier_country == "United States"
    assert "bolt may be loose" in r.defect and "tool was worn" in r.cause


# ---------------- answers ----------------
def test_no_code_reads_the_question():
    """The graph agent chooses the tools: nothing in the graph's code picks a path from the question's words."""
    src = (ROOT / "kg" / "answers.py").read_text(encoding="utf-8")
    assert "re.compile" not in src and "def read(" not in src and not (ROOT / "kg" / "ask.py").exists() and not (ROOT / "kg" / "cypher_check.py").exists()


def test_model_years_are_written_as_spans():
    assert answers.span([2020, 2021, 2023]) == "2020 to 2021, 2023"


def test_a_question_never_reaches_the_cypher_text():
    """Values go in as parameters; only fixed fragments and relationship types checked against the ontology are put into the text."""
    tree = ast.parse((ROOT / "kg" / "store_neo4j.py").read_text(encoding="utf-8"))
    put = {ast.unparse(v.value) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values if isinstance(v, ast.FormattedValue)}
    assert put <= {"COUNTS", "RANK", "SOURCE", "pattern", "rel(relation)", "relation"}
    with pytest.raises(ValueError):
        store_neo4j.rel("builds]->() DETACH DELETE (x")


def test_the_page_can_ask_only_for_groups_the_ontology_has():
    for bad in ("out.builds", "up.builds.model", "out.drop.model", "out.builds.person", ""):
        assert service.links(None, "plant:x", bad) is None
