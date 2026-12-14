#!/usr/bin/env python3
"""Build the private issue index behind the Explorer table (data/interim/rw_issues.db).

One row per India-affiliated Retraction Watch record, plus the exact figure / table / section each
published notice names, resolved against the paper's own open-access full text where PMC serves it.

These rows are *published notices*, not RIS-India detections. They live in their own database so they
never enter the screening funnel or any denominator. No contributor names are stored (S1).

  python3 main/src/pipeline/build_issue_index.py --pilot 50   # measure first (writes nothing)
  python3 main/src/pipeline/build_issue_index.py              # full build; re-runs reuse the cache
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import random
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

MAIN_DIR = Path(__file__).resolve().parents[2]
if str(MAIN_DIR / "src") not in sys.path:
    sys.path.insert(0, str(MAIN_DIR / "src"))

from pipeline.match_descriptions import match  # noqa: E402
from pipeline.paper_text import (  # noqa: E402
    EFETCH_URL, Paper, cache_path, clean, extract_mentions, fetch_articles, http_get, ids_to_pmcid,
    load_article, mention_label, node_text, notice_text,
)
from pipeline.retraction_watch_baseline import map_subject_to_profile  # noqa: E402

RAW_CSV = MAIN_DIR / "data" / "raw" / "retraction_watch.csv"
ISSUES_DB = MAIN_DIR / "data" / "interim" / "rw_issues.db"
LOOKUP_CACHE = MAIN_DIR / "data" / "interim" / "rw_lookup_cache.json"

# Exact Retraction Watch reasons -> what is wrong with the paper, in neutral terms (S2).
# Reasons describing process ("Investigation by ...", "Objections by ...") are kept verbatim in the detail view only.
ISSUE_RULES: list[tuple[str, str]] = [
    ("Image duplication or alteration", r"\bimages?\b(?!.*not provided)"),
    ("Data problem", r"concerns/issues about data|unreliable data|error in data|duplication of data|plagiarism of data|of data$|data and/or images not provided"),
    ("Results unreliable", r"results|not reproducible"),
    ("Text overlap", r"plagiarism (of text|of/in article)|euphemisms for plagiarism|duplication of text|taken from dissertation"),
    ("Duplicate publication", r"duplication of/in article|euphemisms for duplication|duplication of content|salami"),
    ("Peer review compromised", r"peer review|rogue editor"),
    ("Paper mill", r"paper mill"),
    ("Referencing problem", r"referencing|cites retracted"),
    ("Computer-generated text", r"computer-aided"),
    ("Authorship or affiliation", r"authorship|affiliation|approval from author"),
    ("Ethics or consent", r"irb/iacuc|consent|human subject|animal welfare|ethical violations|conflict of interest"),
    ("Methods or analysis error", r"error in (analyses|methods|text|materials|cell)|issues about methods|contamination"),
    ("Publisher error", r"error by journal"),
]
ISSUE_TYPES = [n for n, _ in ISSUE_RULES] + ["Not stated"]
TIERS = {"A": "A", "B": "B", "C1": "C1"}

SCHEMA = """
CREATE TABLE records (
  record_id TEXT PRIMARY KEY, doi TEXT, notice_doi TEXT, pmid TEXT, notice_pmid TEXT, pmcid TEXT, notice_pmcid TEXT,
  title TEXT, journal TEXT, publisher TEXT, year INTEGER, notice_date TEXT, notice_type TEXT, field_profile TEXT,
  tier TEXT, institution TEXT, reasons_json TEXT, issue_types_json TEXT, links_json TEXT,
  notice_text TEXT, notice_source TEXT, has_text INTEGER);
CREATE TABLE locations (
  record_id TEXT, ord INTEGER, label TEXT, kind TEXT, num TEXT, status TEXT, block TEXT, section TEXT, section_type TEXT,
  url TEXT, quotes_json TEXT, found_by TEXT, PRIMARY KEY (record_id, ord));
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
"""


def issue_types(reasons: list[str]) -> list[str]:
    out = [name for name, rx in ISSUE_RULES if any(re.search(rx, r, re.I) for r in reasons)]
    return out or ["Not stated"]


def iso_date(raw: str) -> str:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw or "")
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else ""


def load_aliases() -> list[tuple[re.Pattern[str], str, str]]:
    doc = yaml.safe_load((MAIN_DIR / "config" / "tiers.yaml").read_text(encoding="utf-8")) or {}
    out = []
    for inst in doc.get("institutions", []):
        if inst.get("tier") in TIERS:
            for a in inst.get("rw_aliases") or []:
                out.append((re.compile(rf"(?<!\w){re.escape(a.lower())}(?!\w)"), inst["display_name"], inst["tier"]))
    return out


def indian_institutions(raw: str, aliases: list[tuple[re.Pattern[str], str, str]]) -> tuple[list[str], str]:
    """Names of the Indian institutions in a Retraction Watch affiliation string, and the best-matching tier."""
    names: list[str] = []
    tiers: set[str] = set()
    for aff in (raw or "").split(";"):
        aff = clean(aff)
        if not re.search(r"\bindia\b", aff, re.I):
            continue
        hit = next(((n, t) for rx, n, t in aliases if rx.search(aff.lower())), None)
        if hit:
            name = hit[0]
            tiers.add(hit[1])
        else:
            parts = [p.strip() for p in aff.split(",")]
            org = [p for p in parts if re.search(r"universit|institut|college|iit\b|nit\b|vidya|hospital|academy|council|laborator|centre|center", p, re.I)
                   and not re.match(r"(department|dept|school|faculty|division|centre for|center for)\b", p, re.I)]
            name = next((p for p in org if re.search(r"universit", p, re.I)), org[0] if org else parts[0])
        if name and name not in names:
            names.append(name)
    return names, next((t for t in ("A", "B", "C1") if t in tiers), "Other")


def real_id(v: str) -> str:
    v = (v or "").strip()
    return "" if v in ("", "0") or v.lower() in ("unavailable", "na") else v


def load_records() -> list[dict[str, Any]]:
    aliases = load_aliases()
    out = []
    with RAW_CSV.open("r", encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            if "india" not in [c.strip().lower() for c in (row.get("Country") or "").split(";")]:
                continue
            reasons = [clean(r).lstrip("+") for r in (row.get("Reason") or "").split(";") if clean(r)]
            insts, tier = indian_institutions(row.get("Institution") or "", aliases)
            date = iso_date(row.get("OriginalPaperDate") or "")
            links = re.findall(r"https?://[^\s;,]+", f"{row.get('URLS') or ''} {row.get('Notes') or ''}")
            out.append({
                "record_id": row["Record ID"], "doi": real_id(row.get("OriginalPaperDOI")), "notice_doi": real_id(row.get("RetractionDOI")),
                "pmid": real_id(row.get("OriginalPaperPubMedID")), "notice_pmid": real_id(row.get("RetractionPubMedID")),
                "title": clean(row.get("Title")), "journal": clean(row.get("Journal")), "publisher": clean(row.get("Publisher")),
                "year": int(date[:4]) if date else None, "notice_date": iso_date(row.get("RetractionDate") or ""),
                "notice_type": clean(row.get("RetractionNature")) or "Unknown",
                "field_profile": map_subject_to_profile(row.get("Subject") or ""), "tier": tier, "institution": insts,
                "reasons": reasons, "issue_types": issue_types(reasons), "links": sorted(set(links)),
            })
    return out


def chunks(seq: list[Any], n: int):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def resolve_pmcids(recs: list[dict[str, Any]], cache: dict[str, Any]) -> None:
    for idtype, keys in (("doi", ("doi", "notice_doi")), ("pmid", ("pmid", "notice_pmid"))):
        known = cache.setdefault(idtype, {})
        want = sorted({r[k].lower() for r in recs for k in keys if r[k]} - known.keys())
        # A comma or space would split the request's ID list, so such malformed IDs are left unresolved.
        want = [w for w in want if not re.search(r"[,\s]", w) and (idtype == "pmid" or w.startswith("10."))]
        for i, part in enumerate(chunks(want, 100)):
            got = ids_to_pmcid(part, idtype)
            known.update({w: got.get(w, "") for w in part})
            if i % 10 == 0:
                print(f"  {idtype} lookup {min((i + 1) * 100, len(want))}/{len(want)}", flush=True)
    for r in recs:
        for pre in ("", "notice_"):
            r[pre + "pmcid"] = cache["doi"].get(r[pre + "doi"].lower()) or cache["pmid"].get(r[pre + "pmid"]) or ""


def fetch_all(pmcids: list[str], cache: dict[str, Any], batch: int) -> None:
    missing = set(cache.setdefault("no_xml", []))
    todo = [p for p in sorted(set(pmcids)) if p not in missing and not cache_path(p).is_file()]
    for i, part in enumerate(chunks(todo, batch)):
        try:
            fetch_articles(part)
        except Exception as exc:  # a failed batch is retried on the next run, not recorded as missing
            print(f"  batch {i} failed: {exc}", flush=True)
            continue
        cache["no_xml"] += [p for p in part if not cache_path(p).is_file()]
        if i % 10 == 0:
            print(f"  full text {min((i + 1) * batch, len(todo))}/{len(todo)}", flush=True)


def pubmed_abstracts(pmids: list[str], cache: dict[str, Any]) -> dict[str, str]:
    known = cache.setdefault("abstract", {})
    todo = [p for p in sorted(set(pmids)) if p not in known]
    for part in chunks(todo, 200):
        r = http_get(EFETCH_URL, {"db": "pubmed", "id": ",".join(part), "retmode": "xml", "tool": "ris-india"}, 120)
        got = {a.findtext("./MedlineCitation/PMID"): " ".join(node_text(t) for t in a.iter("AbstractText"))
               for a in ET.fromstring(r.content).iter("PubmedArticle")}
        known.update({p: got.get(p, "") for p in part})
    return known


def crossref_abstracts(dois: list[str], cache: dict[str, Any]) -> dict[str, str]:
    """Notice wording that publishers deposit openly with Crossref."""
    known = cache.setdefault("crossref", {})
    todo = [d for d in sorted(set(dois)) if d not in known and d.startswith("10.") and not re.search(r"[,\s]", d)]
    for i, part in enumerate(chunks(todo, 40)):
        try:
            r = http_get("https://api.crossref.org/works", {"filter": ",".join(f"doi:{d}" for d in part), "rows": 100, "select": "DOI,abstract"}, 60)
        except Exception as exc:
            print(f"  crossref batch {i} failed: {exc}", flush=True)
            continue
        got = {x["DOI"].lower(): clean(html.unescape(re.sub(r"<[^>]+>", " ", x.get("abstract") or ""))) for x in r.json()["message"]["items"]}
        known.update({d: got.get(d, "") for d in part})
        if i % 25 == 0:
            print(f"  crossref {min((i + 1) * 40, len(todo))}/{len(todo)}", flush=True)
    return known


NOTICE_TYPES = ("retraction", "correction", "expression-of-concern", "editorial", "letter", "article-commentary", "addendum", "announcement", "other", "news")


def read_notice(rec: dict[str, Any], abstracts: dict[str, str], crossref: dict[str, str]) -> tuple[str, str]:
    npc = rec["notice_pmcid"]
    if npc and npc != rec["pmcid"]:
        art = load_article(npc)
        if art is not None:
            text = notice_text(art)
            # A "notice" ID that resolves to a whole paper is a data-entry slip, not a notice.
            if text and (len(text) < 15000 or art.get("article-type") in NOTICE_TYPES[:3]):
                return text[:20000], f"https://pmc.ncbi.nlm.nih.gov/articles/{npc}/"
    npm = rec["notice_pmid"]
    if npm and npm != rec["pmid"] and abstracts.get(npm):
        return abstracts[npm][:20000], f"https://pubmed.ncbi.nlm.nih.gov/{npm}/"
    ndoi = rec["notice_doi"]
    if ndoi and ndoi.lower() != rec["doi"].lower() and crossref.get(ndoi.lower()):
        return crossref[ndoi.lower()][:20000], f"https://doi.org/{ndoi}"
    return "", ""


def locate_all(rec: dict[str, Any], text: str, ai: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    art = load_article(rec["pmcid"]) if rec["pmcid"] else None
    paper = Paper(art, rec["pmcid"]) if art is not None else None
    has_text = bool(paper and paper.has_text)
    locs = []
    for m in extract_mentions(text):
        if m["elsewhere"]:
            continue
        hit = paper.locate(m) if has_text else {"status": "no_full_text"}
        locs.append({"label": mention_label(m), "kind": m["kind"], "num": m["num"], "quotes": m["quotes"], **hit})
    if has_text and text and not any(x["status"] == "located" for x in locs):
        # Local rules found nothing to open. Ask the cheap model, within the caller's live-call allowance.
        live = ai["left"] > 0 and ai["usage"].get("errors", 0) < 10
        before = ai["usage"].get("new_calls", 0)
        hits = match(text, paper, live, ai["usage"])
        ai["left"] -= ai["usage"].get("new_calls", 0) - before
        if hits and ai["show"]:
            print("\nAI", rec["doi"], *[f"\n   {h['label']} | {h['section'][:60]} | {h['quotes'][0]}" for h in hits])
        locs += hits or []
    kinds = {"figure": 0, "table": 1, "section": 2}
    locs.sort(key=lambda x: (x["status"] != "located", x["num"].startswith("S"), kinds[x["kind"]], int(re.sub(r"\D", "", x["num"]) or 0)))
    return has_text, locs


def write_db(recs: list[dict[str, Any]], stats: dict[str, Any]) -> None:
    tmp = ISSUES_DB.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    conn.executescript(SCHEMA)
    for r in recs:
        conn.execute(
            "INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["record_id"], r["doi"], r["notice_doi"], r["pmid"], r["notice_pmid"], r["pmcid"], r["notice_pmcid"], r["title"], r["journal"],
             r["publisher"], r["year"], r["notice_date"], r["notice_type"], r["field_profile"], r["tier"], "; ".join(r["institution"]),
             json.dumps(r["reasons"]), json.dumps(r["issue_types"]), json.dumps(r["links"]), r["notice_text"], r["notice_source"], int(r["has_text"])),
        )
        conn.executemany(
            "INSERT OR REPLACE INTO locations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(r["record_id"], i, x["label"], x["kind"], x["num"], x["status"], x.get("block", ""), x.get("section", ""), x.get("section_type", ""),
              x.get("url", ""), json.dumps(x["quotes"]), x.get("by", "notice")) for i, x in enumerate(r["locations"])],
        )
    conn.executemany("INSERT INTO meta VALUES (?,?)", [(k, json.dumps(v)) for k, v in stats.items()])
    conn.commit()
    conn.close()
    tmp.replace(ISSUES_DB)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ai", type=int, default=0, metavar="N", help="Allow up to N new OpenRouter calls for notices local rules cannot place (cached answers are always reused)")
    ap.add_argument("--show-ai", action="store_true", help="Print every accepted AI match for review")
    ap.add_argument("--pilot", type=int, default=0, help="Random sample of N records; prints coverage and examples, writes no database")
    args = ap.parse_args()
    t0 = time.time()

    recs = load_records()
    if args.pilot:
        recs = random.Random(7).sample(recs, args.pilot)
    cache = json.loads(LOOKUP_CACHE.read_text()) if LOOKUP_CACHE.is_file() else {}
    try:
        resolve_pmcids(recs, cache)
        fetch_all([r["notice_pmcid"] for r in recs if r["notice_pmcid"] and r["notice_pmcid"] != r["pmcid"]], cache, 60)
        fetch_all([r["pmcid"] for r in recs if r["pmcid"]], cache, 15)
        abstracts = pubmed_abstracts([r["notice_pmid"] for r in recs if r["notice_pmid"]], cache)
        crossref = crossref_abstracts([r["notice_doi"].lower() for r in recs if r["notice_doi"] and r["notice_doi"].lower() != r["doi"].lower()], cache)
    finally:
        LOOKUP_CACHE.write_text(json.dumps(cache))

    ai = {"left": args.ai, "usage": {}, "show": args.show_ai}
    for r in recs:
        r["notice_text"], r["notice_source"] = read_notice(r, abstracts, crossref)
        try:
            r["has_text"], r["locations"] = locate_all(r, r["notice_text"], ai)
        except ET.ParseError as exc:
            print(f"  unreadable XML for {r['pmcid']}: {exc}")
            r["has_text"], r["locations"] = False, []

    located = [r for r in recs if any(x["status"] == "located" for x in r["locations"])]
    stats = {
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "records": len(recs),
        "with_notice_text": sum(bool(r["notice_text"]) for r in recs),
        "with_full_text": sum(r["has_text"] for r in recs),
        "naming_a_place": sum(bool(r["locations"]) for r in recs),
        "located_in_text": len(located),
        "located_by_ai_only": sum(all(x.get("by") == "ai" for x in r["locations"] if x["status"] == "located") for r in located),
        "ai_usage": ai["usage"],
        "locations_by_status": dict(Counter(x["status"] for r in recs for x in r["locations"])),
        "issue_types": dict(Counter(t for r in recs for t in r["issue_types"])),
        "tiers": dict(Counter(r["tier"] for r in recs)),
    }
    print(json.dumps(stats, indent=1), f"\n{time.time() - t0:.0f}s")
    if args.pilot:
        for r in located[:8]:
            print("-", r["doi"], [(x["label"], x["status"], x.get("section", "")[:60]) for x in r["locations"]], "|", (r["locations"][0]["quotes"] or [""])[0][:160])
        return 0
    write_db(recs, stats)
    print(f"Wrote {ISSUES_DB}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
