from investigator.agents.sql_agent import SqlOut, _build

EV = "ev:ford-us-sales-2025-q3.pdf@baab0d904830.sales-pdf-2:p4/r26/q_cur"
OUT = SqlOut(sql="select 1", search="", company="ford", title="Ford Maverick 2025 Q3 sales.")


def test_rows_with_a_real_evidence_id_become_linked_findings_and_the_column_is_hidden():
    a = _build("q", OUT, ["label", "period", "value", "evidence_id"], [("Maverick", "2025Q3", 34848, EV)], [], None, {EV})
    assert a.tables[0]["rows"] == [{"label": "Maverick", "period": "2025Q3", "value": 34848}]
    assert len(a.claims) == 1 and a.claims[0].status == "measured" and a.claims[0].evidence == [EV] and "34,848" in a.claims[0].text
    assert EV in a.evidence and "findings" in a.direct_answer


def test_an_evidence_id_the_database_does_not_know_is_not_linked():
    a = _build("q", OUT, ["label", "evidence_id"], [("Maverick", "ev:made-up@000:p1")], [], None, set())
    assert a.claims == [] and "evidence_id" not in a.tables[0]["rows"][0]
