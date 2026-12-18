import io, logging
from investigator.core import logs


def test_secrets_never_reach_a_log_line_or_traceback():
    buf = io.StringIO()
    h = logging.StreamHandler(buf); h.setFormatter(logging.Formatter("%(message)s"))
    lg = logging.getLogger("investigator.test_logs"); lg.handlers = [h]; lg.propagate = False; lg.setLevel(logging.INFO)
    logs.NAMES = logs.NAMES + ("investigator.test_logs",)
    logs.install()
    try:
        raise RuntimeError("connect failed postgresql://u:hunter2@db.example.com:5432/postgres key gsk_abcdefghijklmnop12345 password=hunter2")
    except RuntimeError:
        lg.exception("run failed with token=abc123def456")
    out = buf.getvalue()
    assert "hunter2" not in out and "gsk_abcdefghij" not in out and "abc123def456" not in out and "[redacted]" in out and "run failed" in out
