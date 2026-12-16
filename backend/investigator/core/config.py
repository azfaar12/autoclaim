"""Settings: reads the same variable names as the Next.js app (.env at repo root)."""
from __future__ import annotations
import os
from pathlib import Path
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")


def corpus_dir() -> Path:
    p = Path(os.environ.get("CORPUS_DIR", "data/automaker-research"))
    return p if p.is_absolute() else REPO_ROOT / p


def database_url() -> str | None:
    return os.environ.get("DATABASE_URL")


def groq_key() -> str | None:
    # Existing app uses GROQ_API (not GROQ_API_KEY); accept both.
    return os.environ.get("GROQ_API") or os.environ.get("GROQ_API_KEY")


def groq_model() -> str:
    return os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")


def supabase_url() -> str | None:
    return os.environ.get("NEXT_PUBLIC_SUPABASE_URL")


def groq_fallback_model() -> str | None:
    """Second model with its own per-minute limit; used when the primary is rate limited. Empty string disables."""
    v = os.environ.get("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")
    return v or None
