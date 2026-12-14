#!/usr/bin/env python3
"""Which journal each paper is in, and how often that journal is cited.

The official Journal Impact Factor is licensed, so this uses OpenAlex's open equivalent: citations received in a year
by what the journal published in the two years before, per paper (`2yr_mean_citedness`, CC0 bulk file, no key needed).
Both downloads live outside the Drive backup. Only the small index built from them is used later.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import requests

MAIN_DIR = Path(__file__).resolve().parents[2]
if str(MAIN_DIR / "src") not in sys.path:
    sys.path.insert(0, str(MAIN_DIR / "src"))

from pipeline.paper_text import CACHE_DIR, USER_AGENT  # noqa: E402

RAW = CACHE_DIR.parent / "journals"
INDEX = MAIN_DIR / "data" / "interim" / "journal_impact.json.gz"
DOIS = INDEX.with_name("frame_dois.txt.gz")  # to skip an arXiv paper whose published version is in the PubMed Central list
BULK = "https://openalex.s3.amazonaws.com/data/jsonl/sources/"
PMC_IDS = "https://ftp.ncbi.nlm.nih.gov/pub/pmc/PMC-ids.csv.gz"
MIN_RECENT = 40  # papers in the last two full years; with fewer, one much-cited paper gives a wild average


def get(url: str) -> bytes:
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=180)
    r.raise_for_status()
    return r.content


def _recent(source: dict) -> int:
    year = date.today().year
    return sum(y.get("works_count") or 0 for y in source.get("counts_by_year") or [] if year - 2 <= y.get("year", 0) < year)


def impact_by_issn() -> dict[str, list]:
    """ISSN -> [impact, journal name]."""
    out: dict[str, list] = {}

    def one(entry: dict) -> list[dict]:
        keep = []
        for line in io.TextIOWrapper(io.BytesIO(gzip.decompress(get(entry["url"].replace("s3://openalex/", "https://openalex.s3.amazonaws.com/")))), encoding="utf-8"):
            s = json.loads(line)
            if s.get("type") == "journal" and s.get("issn") and _recent(s) >= MIN_RECENT:
                keep.append({"issn": s["issn"], "name": s["display_name"], "impact": (s.get("summary_stats") or {}).get("2yr_mean_citedness") or 0})
        return keep

    entries = json.loads(get(BULK + "manifest.json"))
    entries = entries.get("entries") if isinstance(entries.get("entries"), list) else entries["files"]
    with ThreadPoolExecutor(4) as ex:
        for part in ex.map(one, entries):
            for s in part:
                for i in s["issn"]:
                    out[i] = [round(s["impact"], 3), s["name"]]
    return out


def build(wanted: set[str]) -> dict:
    """Index for the papers in the frame: {"journals": [[name, impact]], "papers": {pmcid: journal number}}."""
    RAW.mkdir(parents=True, exist_ok=True)
    ids = RAW / "PMC-ids.csv.gz"
    if not ids.is_file():
        ids.write_bytes(get(PMC_IDS))
    by_issn = impact_by_issn()
    journals: list[list] = []
    number: dict[str, int] = {}
    papers: dict[str, int] = {}
    dois: dict[str, str] = {}
    with gzip.open(ids, "rt", encoding="utf-8", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            if r["PMCID"] not in wanted:
                continue
            hit = by_issn.get(r["eISSN"].strip()) or by_issn.get(r["ISSN"].strip())
            key = hit[1] if hit else r["Journal Title"]
            if key not in number:
                number[key] = len(journals)
                journals.append([key, hit[0] if hit else None])
            papers[r["PMCID"]] = number[key]
            if r["DOI"]:
                dois[r["DOI"].lower()] = r["PMCID"]
    out = {"journals": journals, "papers": papers}
    DOIS.write_bytes(gzip.compress("\n".join(dois).encode()))
    INDEX.write_bytes(gzip.compress(json.dumps(out).encode()))
    return out


def load() -> dict:
    return json.loads(gzip.decompress(INDEX.read_bytes())) if INDEX.is_file() else {"journals": [], "papers": {}}


def frame_dois() -> set[str]:
    return set(gzip.decompress(DOIS.read_bytes()).decode().split("\n")) if DOIS.is_file() else set()


if __name__ == "__main__":
    frame = json.loads(gzip.decompress((MAIN_DIR / "data" / "interim" / "frame_development.json.gz").read_bytes()))["order"]
    x = build(set(frame))
    n: dict[int, int] = {}
    for j in x["papers"].values():
        n[j] = n.get(j, 0) + 1
    ranked = sorted(range(len(x["journals"])), key=lambda j: -(x["journals"][j][1] or 0))
    print(len(frame), "papers,", len(x["papers"]), "matched,", len(x["journals"]), "journals,", sum(n[j] for j in n if x["journals"][j][1] is None), "papers without an impact value")
    for j in ranked[:45]:
        print(x["journals"][j][1], n[j], x["journals"][j][0])
