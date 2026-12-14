#!/usr/bin/env python3
"""Build the public site in main/docs/ and its data in main/data/public/.

What goes public, under safeguards S1-S9: the method, the detectors and their test results, counts from our own
checks, and published notices as rows without titles, DOIs, journals or institutions. No paper we flagged is named or
listed row by row. This script reads the same counts and pages as the private dashboard, so the two cannot drift.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

MAIN_DIR = Path(__file__).resolve().parents[2]
for p in (str(MAIN_DIR / "src"), str(MAIN_DIR / "explorer" / "api")):
    if p not in sys.path:
        sys.path.insert(0, p)

from issues import SOURCE_NOTICE, SOURCE_SCREEN, IssueStore  # noqa: E402
from pipeline.tracker_db import DEFAULT_DB_PATH, utc_now_iso  # noqa: E402

WEB, DOCS, PUBLIC = MAIN_DIR / "explorer" / "web", MAIN_DIR / "docs", MAIN_DIR / "data" / "public"
SITE = MAIN_DIR / "explorer" / "public_site"
COLUMNS = ("degree", "issues", "places", "field", "published", "outcome", "notice_year")


def table(rows: list[dict]) -> dict:
    """Notices as index-coded rows, sorted by content so that their order gives nothing away."""
    lists: dict[str, list[str]] = {}

    def code(col: str, v: str) -> int:
        seen = lists.setdefault(col, [])
        if v not in seen:
            seen.append(v)
        return seen.index(v)

    out = [[code("degree", r["degree"]), sorted(code("issues", i) for i in r["issues"]), sorted(code("places", p) for p in r["places"]), code("field", r["field"]),
            r["year"] or 0, code("outcome", r["status"]), int((r["date"] or "0")[:4])] for r in rows]
    out.sort(key=lambda r: (-r[6], -r[4], r))
    return {"columns": COLUMNS, "lists": lists, "rows": out}


def method_page() -> str:
    page = (WEB / "method.html").read_text(encoding="utf-8")
    page = re.sub(r"<(div|p)\b[^>]*\bdata-private\b[^>]*>.*?</\1>", "", page, flags=re.S)
    page = re.sub(r'<nav aria-label="Sections">.*?</nav>', '<nav aria-label="Sections">\n      <a href="./">Results</a><a href="method.html" aria-current="page">Methodology</a><a href="https://github.com/sanh2o/ris-india">Code</a>\n    </nav>', page, flags=re.S)
    assert "data-private" not in page and 'href="status"' not in page
    return page


def build() -> dict:
    store = IssueStore(MAIN_DIR / "data" / "interim" / "rw_issues.db", DEFAULT_DB_PATH)
    rows, m = store.rows(), store.method()
    ours = [r for r in rows if r["source"] == SOURCE_SCREEN]
    m["updated_utc"] = utc_now_iso()
    m["fields_checked"] = Counter(r["field"] for r in ours if r["view"] in ("ours", "clean")).most_common()
    DOCS.mkdir(exist_ok=True)
    for name in ("explorer.css",):
        (DOCS / name).write_bytes((WEB / name).read_bytes())
    for f in SITE.iterdir():
        (DOCS / f.name).write_bytes(f.read_bytes())
    (DOCS / "method.html").write_text(method_page(), encoding="utf-8")
    (DOCS / "method.js").write_text((WEB / "method.js").read_text(encoding="utf-8").replace('fetch("api/method")', 'fetch("summary.json")'), encoding="utf-8")
    (DOCS / "summary.json").write_text(json.dumps(m, separators=(",", ":")) + "\n", encoding="utf-8")
    (DOCS / "notices.json").write_text(json.dumps(table([r for r in rows if r["source"] == SOURCE_NOTICE]), separators=(",", ":")) + "\n", encoding="utf-8")
    (DOCS / ".nojekyll").write_text("")
    (PUBLIC / "screen_summary.json").write_text(json.dumps({k: m[k] for k in ("updated_utc", "frame", "collected", "screened", "flagged", "standing", "nothing_flagged", "not_checked", "second_look", "checks", "person_reviewed")}, indent=2) + "\n", encoding="utf-8")
    return m


if __name__ == "__main__":
    s = build()
    print(f"Site built: {s['notices']:,} notices, {s['screened']:,} papers checked, {s['flagged']:,} flagged")
