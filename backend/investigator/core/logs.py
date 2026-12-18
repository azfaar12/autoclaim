"""Keep secrets out of server logs: every formatted log line, including tracebacks, passes through the same redaction used for stored errors."""
from __future__ import annotations
import logging

from investigator.core.guardrails import SECRET

NAMES = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "investigator")


class _Redacting(logging.Formatter):
    def __init__(self, inner: logging.Formatter | None):
        super().__init__()
        self.inner = inner or logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return SECRET.sub("[redacted]", self.inner.format(record))


def install() -> None:
    """Idempotent. Wraps the formatter of every existing handler, and adds a redacting stderr handler if the root logger has none."""
    root = logging.getLogger()
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
        if root.level == logging.NOTSET or root.level > logging.INFO:
            root.setLevel(logging.INFO)
    for name in NAMES:
        for h in logging.getLogger(name).handlers:
            if not isinstance(h.formatter, _Redacting):
                h.setFormatter(_Redacting(h.formatter))
