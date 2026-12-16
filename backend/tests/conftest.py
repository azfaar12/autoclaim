import json, pathlib, pytest
from investigator.tools.sales_store import SalesStore, PRIMARY_SALES_FILES as PRIMARY, EXTRA_SALES_FILES as EXTRA
HERE = pathlib.Path(__file__).parent

@pytest.fixture(scope="session")
def store():
    return SalesStore(PRIMARY + EXTRA)

def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))
