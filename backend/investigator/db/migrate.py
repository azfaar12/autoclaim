"""Schema migrations are managed by Alembic (backend/alembic). These helpers wrap it for the CLI."""
from __future__ import annotations
from pathlib import Path
from alembic import command
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[2]


def _cfg() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return cfg


def upgrade(revision: str = "head") -> None:
    command.upgrade(_cfg(), revision)


def current() -> None:
    command.current(_cfg(), verbose=True)


def history() -> None:
    command.history(_cfg(), indicate_current=True)
