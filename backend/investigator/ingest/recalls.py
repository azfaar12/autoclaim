"""Stream NHTSA recall flat file; keep Ford/GM makes; preserve raw rows."""
from __future__ import annotations
import re, zipfile
from dataclasses import dataclass
from datetime import date
from typing import Iterator
from investigator.core.config import corpus_dir

TARGET_MAKES = {"FORD", "LINCOLN", "CHEVROLET", "BUICK", "GMC", "CADILLAC"}
FIELDS = ["RECORD_ID", "CAMPNO", "MAKETXT", "MODELTXT", "YEARTXT", "MFGCAMPNO", "COMPNAME", "MFGNAME",
          "BGMAN", "ENDMAN", "RCLTYPECD", "POTAFF", "ODATE", "INFLUENCED_BY", "MFGTXT", "RCDATE", "DATEA",
          "RPNO", "FMVSS", "DESC_DEFECT", "CONEQUENCE_DEFECT", "CORRECTIVE_ACTION", "NOTES", "RCL_CMPT_ID",
          "MFR_COMP_NAME", "MFR_COMP_DESC", "MFR_COMP_PTNO", "DO_NOT_DRIVE", "PARK_OUTSIDE"]
ZIP_NAME = "recalls-post-2010.zip"
MEMBER = "FLAT_RCL_POST_2010.txt"


def parse_date(s: str) -> date | None:
    s = (s or "").strip()
    if re.fullmatch(r"\d{8}", s):
        try:
            return date(int(s[:4]), int(s[4:6]), int(s[6:]))
        except ValueError:
            return None
    return None


@dataclass
class Stats:
    rows_total: int = 0
    rows_kept: int = 0
    rows_rejected: int = 0
    rejected_examples: list[str] = None


def stream_rows(makes: set[str] | None = TARGET_MAKES, stats: Stats | None = None) -> Iterator[dict]:
    """Yield dict rows for the requested makes (exact MAKETXT match, original text preserved)."""
    stats = stats if stats is not None else Stats()
    stats.rejected_examples = stats.rejected_examples or []
    with zipfile.ZipFile(corpus_dir() / ZIP_NAME) as z, z.open(MEMBER) as f:
        for raw in f:
            stats.rows_total += 1
            parts = raw.decode("latin-1").rstrip("\r\n").split("\t")
            if len(parts) != len(FIELDS):
                stats.rows_rejected += 1
                if len(stats.rejected_examples) < 5:
                    stats.rejected_examples.append(f"row {stats.rows_total}: {len(parts)} fields")
                continue
            if makes is not None and parts[2].strip().upper() not in makes:
                continue
            stats.rows_kept += 1
            yield dict(zip(FIELDS, parts))
