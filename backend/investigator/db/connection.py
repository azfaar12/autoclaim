from __future__ import annotations
import psycopg
from investigator.core.config import database_url


def connect(**kw) -> psycopg.Connection:
    url = database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg.connect(url, **kw)
