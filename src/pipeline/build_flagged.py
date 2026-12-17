"""The public Flagged papers page: the private dashboard's own table and reader, fed from static files.

  flagged/index.html      the Explorer page, with explorer.js unchanged from explorer/web/
  flagged/static-api.js   answers the Explorer's three API calls in the visitor's browser (explorer/public_flagged/)
  flagged/rows.json       one row per flagged paper
  flagged/d/<nn>.json     what was flagged and where, in files by the last two digits of the paper's number

No paper text is hosted. The reader loads it from PubMed Central in the visitor's browser and marks the flagged
passage; here only the quoted words and the place are kept. Left out: flags the AI second look cleared, shared text
that is only a list of people or affiliations (it is no concern, and quoting it would publish names, S1), institutions,
and any word the S2 safeguard bans. Every record carries a public_status, so publish_guard.py checks it (S3).
"""
from __future__ import annotations

import html
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import quote

MAIN = Path(__file__).resolve().parents[2]
for _p in (str(MAIN), str(MAIN / "src"), str(MAIN / "explorer" / "api")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from guards.publish_guard import S1_FORBIDDEN_KEYS, S2_FORBIDDEN_RE  # noqa: E402
from issues import CLEARED, SOURCE_SCREEN, IssueStore, _rows  # noqa: E402
from pipeline.paper_text import Paper, load_article, paper_url  # noqa: E402

WEB, STATIC = MAIN / "explorer" / "web", MAIN / "explorer" / "public_flagged"
ROW_KEYS = ("degree", "points", "year", "field", "impact", "journal", "issues", "place_list", "places", "where_section", "status", "date", "checked", "flagged_in")


def safe(v):
    """Drop author-level keys (S1) and blank out words banned from public pages (S2)."""
    if isinstance(v, str):
        return S2_FORBIDDEN_RE.sub("[omitted]", v)
    if isinstance(v, (list, tuple)):
        return [safe(x) for x in v]
    if isinstance(v, dict):
        return {k: safe(x) for k, x in v.items() if str(k).lower() not in S1_FORBIDDEN_KEYS}
    return v


NAME_LISTS = re.compile(r"investigator|affiliation|collaborat|consorti|contributor|author|study group", re.I)


def withheld(detector: str, ctx: dict) -> bool:
    """Flags that are not published: cleared on the second look, or shared text that is a list of names or affiliations."""
    if (ctx.get("second_look") or {}).get("verdict") in CLEARED:
        return True
    section = ctx.get("section") or ""
    return detector == "text_overlap" and (not section or bool(NAME_LISTS.search(section.split(" › ")[-1])))


def shard(pid: str) -> str:
    return re.sub(r"\D", "", pid)[-2:].zfill(2)


def raw_text(block: dict) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", block.get("html", "")))).strip()


def fragment(words: str) -> str:
    """A link ending that makes the browser scroll to these words."""
    return ":~:text=" + quote(" ".join(words.split()[:8]), safe="").replace("-", "%2D")


def place(paper: Paper | None, pid: str, loc: dict) -> dict:
    """Where the flag is: the block the reader marks, and a link to the same place on the source site."""
    base, q = paper_url(pid), (loc["quotes"] or [""])[0]
    block = IssueStore._flagged_block(paper, loc) if paper else None
    if not block:
        return {"block": None, "section": "", "url": base + ("#" + fragment(q) if q else "")}
    text, anchor = raw_text(block), block.get("id") or ""
    if "ref" in block:
        n = int(re.match(r"\d+", text).group()) if re.match(r"\d+", text) else 0
        refs = paper.article.findall("./back//ref")
        anchor = refs[n - 1].get("id") or "" if 0 < n <= len(refs) else ""
        text = text.split(". ", 1)[-1]
    start = " ".join(q.split()[:8])
    words = start if start and start.lower() in text.lower() else text
    url = base + "#" + quote(anchor) + ("" if block["t"] == "table" else fragment(words)) if anchor or block["t"] != "table" else base + "#" + fragment(block["label"])
    return {"block": {"k": block["k"], "t": block["t"], "id": block.get("id") or "", "text": raw_text(block)[:120]}, "section": block["section"], "url": url}


def _places(job: tuple[str, list[dict]]) -> tuple[str, list[dict]]:
    pid, locs = job
    try:
        art = load_article(pid)
        paper = Paper(art, pid) if art is not None else None
    except Exception:  # an unreadable cached file only costs the exact place; the quote still shows
        paper = None
    return pid, [place(paper, pid, x) for x in locs]


def collect(store: IssueStore, status_of) -> tuple[list[dict], dict[str, dict]]:
    """(table rows, details by paper). status_of(findings) words the public status, e.g. 'Automated flag for review: ...'."""
    by_pid: dict[str, list[dict]] = {}
    rows = {r["key"][4:]: r for r in store.rows() if r["source"] == SOURCE_SCREEN and r["view"] in ("ours", "both") and r["claim"]}
    hold = {f["finding_id"] for f in _rows(store.pipeline_db, "SELECT finding_id, detector_name, source_context_json FROM findings")
            if withheld(f["detector_name"], json.loads(f["source_context_json"] or "{}"))}
    for pid in rows:
        if locs := [x for x in store._screen_locations(pid) if x["finding"]["id"] not in hold]:
            by_pid[pid] = locs
    with ProcessPoolExecutor(4) as pool:
        places = dict(pool.map(_places, by_pid.items(), chunksize=40))
    table, details = [], {}
    for pid, locs in by_pid.items():
        r = rows[pid]
        title = "" if S2_FORBIDDEN_RE.search(r["title"] or "") else r["title"]
        ident = {"paper_id": pid, "doi": r["doi"] or "", "title": title or f"Title not shown here ({pid})",
                 "public_status": safe(status_of([(x["finding"]["detector"], x["label"]) for x in locs]))}
        row = {**ident, **{k: safe(r[k]) for k in ROW_KEYS}, "claim": safe(locs[0]["finding"]["claim"])}
        row["place_list"] = safe([x["label"] for x in locs])
        table.append(row)
        details[pid] = {**ident, "degree_parts": safe(r["degree_parts"]), "items": [
            {"label": safe(x["label"]), "quotes": safe(x["quotes"]), **safe(p),
             "finding": safe({k: x["finding"][k] for k in ("claim", "second_look", "detector", "version", "signal_tier", "score", "threshold", "evidence")})}
            for x, p in zip(locs, places[pid])]}
    table.sort(key=lambda r: (-r["points"], r["title"].lower()))
    return table, details


def write(out: Path, table: list[dict], details: dict[str, dict], page_head: str, page_nav: str) -> None:
    """flagged/ under `out`: the page, the Explorer's own script, and the data."""
    base = out / "flagged"
    if base.exists():
        for p in sorted(base.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
    (base / "d").mkdir(parents=True)
    dump = lambda p, v: p.write_text(json.dumps(v, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")  # noqa: E731
    dump(base / "rows.json", table)
    shards: dict[str, dict] = defaultdict(dict)
    for pid, d in details.items():
        shards[shard(pid)][pid] = d
    for name, d in shards.items():
        dump(base / "d" / f"{name}.json", d)
    for f in (WEB / "explorer.js", STATIC / "static-api.js"):
        (base / f.name).write_bytes(f.read_bytes())
    page = (WEB / "index.html").read_text(encoding="utf-8")
    for old, new in ((r"<title>.*?</title>", page_head), (r'<link rel="stylesheet" href="explorer.css">', '<link rel="stylesheet" href="../explorer.css">\n  <link rel="stylesheet" href="../site.css">'),
                     (r'<nav aria-label="Sections">.*?</nav>', page_nav), (r'href="api/issues\?format=csv"', 'href="../data/flagged_papers.csv"'),
                     (r'placeholder="Search titles, DOIs, notice wording, figures…"', 'placeholder="Search titles, DOIs, PMC numbers, what was flagged…"'),
                     (r'<script src="explorer.js"></script>', '<script src="static-api.js"></script>\n  <script src="explorer.js"></script>')):
        page, n = re.subn(old, lambda _m, new=new: new, page, count=1, flags=re.S)
        assert n == 1, f"explorer/web/index.html no longer has {old}"
    (base / "index.html").write_text(page, encoding="utf-8")
