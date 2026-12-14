"""Find references to papers that had already been retracted well before this paper was published."""
from __future__ import annotations

import csv
import datetime as dt
import re
from functools import lru_cache
from pathlib import Path

from detectors.common import Finding, plain

NAME, VERSION, TIER = "retracted_reference", "0.2.0", "T2"
LEAD_DAYS = 365  # time a manuscript may reasonably spend in review and production
# Withdrawals that are housekeeping: Cochrane reviews taken down as out of date, corrected versions put in place, publisher slips.
_ROUTINE = re.compile(r"Retract and Replace|Out of Date|Temporary Removal|Error by (?:Journal|Publisher|Journal/Publisher)|Duplicate Publication through Error by Journal", re.I)
RAW_CSV = Path(__file__).resolve().parents[2] / "data" / "raw" / "retraction_watch.csv"


@lru_cache(maxsize=1)
def retractions() -> dict[str, dt.date]:
    out: dict[str, dt.date] = {}
    if not RAW_CSV.is_file():
        return out
    with RAW_CSV.open(encoding="utf-8", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            doi = (r.get("OriginalPaperDOI") or "").strip().lower()
            m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", r.get("RetractionDate") or "")
            if _ROUTINE.search(r.get("Reason") or "") or doi.startswith("10.1002/14651858"):
                continue
            if r.get("RetractionNature") == "Retraction" and doi.startswith("10.") and m and doi != (r.get("RetractionDOI") or "").strip().lower():
                d = dt.date(int(m[3]), int(m[1]), int(m[2]))
                out[doi] = min(d, out.get(doi, d))
    return out


def run(paper, table: dict[str, dt.date] | None = None) -> tuple[list[Finding], int]:
    table = retractions() if table is None else table
    refs = [b for b in paper.blocks if b["t"] == "p" and b.get("ref")]
    if not paper.published:
        return [], 0
    out = []
    for b in refs:
        doi = b["ref"].lower()
        when = table.get(doi)
        text = plain(b)
        if when and (paper.published - when).days > LEAD_DAYS and "retract" not in text.lower():
            out.append(Finding(NAME, VERSION, TIER, "citation", b["k"], f"Reference {text.split('.')[0]}", text,
                               f"This reference was retracted on {when.isoformat()}, {(paper.published - when).days // 30} months before this paper was published, and the list does not say so.",
                               {"reference_doi": doi, "retracted_on": when.isoformat(), "paper_published": paper.published.isoformat()},
                               score=(paper.published - when).days, threshold=LEAD_DAYS))
    return out, len(refs)
