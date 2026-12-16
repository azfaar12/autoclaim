from investigator.ingest import annual

PAGE = """U.S. Sales by Type
The following table shows U.S. sales volume and U.S. wholesales.
U.S. Sales U.S. Wholesales
2022 2023 2022 2023
Electric Vehicles 61,575 72,608 71,418 99,928 
Hybrid Vehicles 106,705 133,743 101,662 146,249 
Internal Combustion Vehicles 1,696,184 1,789,561 1,839,265 1,850,448 
Total Vehicles 1,864,464 1,995,912 2,012,345 2,096,625 
FORD NEXT SEGMENT
"""


def test_parses_four_columns_and_reconciles():
    rows, problems = annual.parse_page(PAGE, "p11")
    assert not problems and len(rows) == 16
    tot = {(r.year, r.basis): r.value for r in rows if r.powertrain == "total"}
    assert tot == {(2022, "us_sales"): 1864464, (2023, "us_sales"): 1995912, (2022, "us_wholesales"): 2012345, (2023, "us_wholesales"): 2096625}
    assert all(r.locator == "p11" and r.line for r in rows)


def test_unreconciled_table_is_reported_not_stored():
    bad = PAGE.replace("1,995,912", "1,995,913")
    rows, problems = annual.parse_page(bad, "p11")
    assert problems and "us_sales 2023" in problems[0]


def test_pages_without_the_table_yield_nothing():
    assert annual.parse_page("Item 7. Management's Discussion", "p3") == ([], [])
    assert annual.parse_page("U.S. Sales by Type\nno wholesales here", "p3") == ([], [])
