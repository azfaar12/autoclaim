from alembic.config import Config
from alembic.script import ScriptDirectory
from investigator.db.migrate import _cfg


def test_single_linear_head():
    sd = ScriptDirectory.from_config(_cfg())
    assert len(sd.get_heads()) == 1
    revs = [r.revision for r in sd.walk_revisions()]
    assert revs[::-1][:3] == ["0001", "0002", "0003"]


def test_base_downgrade_is_blocked():
    import importlib.util, pathlib, pytest
    p = pathlib.Path(__file__).resolve().parents[2] / "alembic" / "versions" / "0001_econ_base.py"
    spec = importlib.util.spec_from_file_location("v1", p); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    with pytest.raises(RuntimeError):
        m.downgrade()
