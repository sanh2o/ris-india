#!/usr/bin/env python3
"""Score every listed paper from 0 to 100, so that costly tests go where an error would matter most.

Three parts, weighted in config/test_ladder.yaml: how often the journal is cited, how often the paper itself is cited
for its field and year, and whether it is clinical. Citations and the clinical mark come from NIH iCite, an open service.
Only PubMed ids are sent. The score orders the work. It says nothing about a paper's quality and is never published per paper.
"""
from __future__ import annotations

import csv
import gzip
import json
import sys
import time
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

import yaml

MAIN_DIR = Path(__file__).resolve().parents[2]
if str(MAIN_DIR / "src") not in sys.path:
    sys.path.insert(0, str(MAIN_DIR / "src"))

from pipeline import journal_impact  # noqa: E402
from pipeline.paper_text import http_get  # noqa: E402

LADDER = MAIN_DIR / "config" / "test_ladder.yaml"
SCORES = MAIN_DIR / "data" / "interim" / "priority.json.gz"
ICITE = "https://icite.od.nih.gov/api/pubs"
BATCH = 220  # longer requests are refused
CACHE = journal_impact.RAW / "icite.json.gz"


def ladder() -> dict:
    return yaml.safe_load(LADDER.read_text(encoding="utf-8"))


def icite(pmids: list[str]) -> dict[str, list]:
    """PubMed id -> [field-adjusted citation ratio or None, clinical, share of human subjects]."""
    have: dict[str, list] = json.loads(gzip.decompress(CACHE.read_bytes())) if CACHE.is_file() else {}
    todo = [p for p in pmids if p not in have]
    for a in range(0, len(todo), BATCH):
        r = http_get(ICITE, {"pmids": ",".join(todo[a:a + BATCH]), "fl": "pmid,relative_citation_ratio,is_clinical,human"}, timeout=120)
        for d in r.json().get("data", []):
            have[str(d["pmid"])] = [d.get("relative_citation_ratio"), bool(d.get("is_clinical")), d.get("human") or 0]
        if a // BATCH % 100 == 99 or a + BATCH >= len(todo):
            CACHE.write_bytes(gzip.compress(json.dumps(have).encode()))
            print(f"{min(a + BATCH, len(todo))}/{len(todo)}", flush=True)
    return have


def rank(values: dict[str, float]) -> dict[str, float]:
    """Each paper's place among the others, 0 to 1."""
    order = sorted(values.values())
    return {k: bisect_left(order, v) / max(len(order) - 1, 1) for k, v in values.items()}


def combine(journal: float, citations: float, clinical: bool, human: float, w: dict) -> int:
    subject = 1.0 if clinical else 0.2 + 0.5 * human
    return round(w["journal"] * journal + w["citations"] * citations + w["subject"] * subject)


def build(wanted: set[str]) -> dict[str, int]:
    idx = journal_impact.load()
    pmid = {}
    with gzip.open(journal_impact.RAW / "PMC-ids.csv.gz", "rt", encoding="utf-8", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            if r["PMCID"] in wanted and r["PMID"]:
                pmid[r["PMCID"]] = r["PMID"]
    facts = icite(sorted(set(pmid.values()), key=int))
    journal = rank({p: idx["journals"][j][1] or 0 for p, j in idx["papers"].items() if p in wanted})
    cited = rank({p: (facts.get(m) or [0])[0] or 0 for p, m in pmid.items()})
    w = ladder()["priority"]
    out = {}
    for p in wanted:
        _, clinical, human = facts.get(pmid.get(p, ""), [None, False, 0])
        out[p] = combine(journal.get(p, 0), cited.get(p, 0), clinical, human, w)
    SCORES.write_bytes(gzip.compress(json.dumps(out).encode()))
    return out


@lru_cache(maxsize=1)
def _load(stamp: int) -> dict[str, int]:
    return json.loads(gzip.decompress(SCORES.read_bytes()))


def load() -> dict[str, int]:
    return _load(SCORES.stat().st_mtime_ns) if SCORES.is_file() else {}


if __name__ == "__main__":
    t = time.time()
    frame = json.loads(gzip.decompress((MAIN_DIR / "data" / "interim" / "frame_development.json.gz").read_bytes()))["order"]
    s = build(set(frame))
    v = sorted(s.values())
    print(len(s), "papers scored in", round(time.time() - t), "s; quarters", [v[len(v) * q // 4] for q in (1, 2, 3)], "top 5% from", v[len(v) * 95 // 100], "highest", v[-1])
