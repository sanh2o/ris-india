"""The Explorer's one big table: published notices + RIS-India screened papers, and the drill-down behind each row.

Rows are merged in memory and re-read only when either database changes. Contributor names are never
selected, filtered or sorted on (Safeguard S1); institutions carry no counts or rates (Safeguard S6).
"""
from __future__ import annotations

import gzip
import json
import sqlite3
import sys
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Optional

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pipeline import arxiv_source, journal_impact, priority  # noqa: E402
from pipeline.paper_text import PAPER_RE, Paper, extract_mentions, ids_to_pmcid, load_article, paper_url, site_name  # noqa: E402

if str(SRC_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SRC_DIR.parent))
from detectors.common import normalise, plain  # noqa: E402

WHOLE = "Not specified"
FIELD_NAMES = {
    "biomedical_life_sciences": "Biomedical / life sciences", "clinical_pharmacy": "Clinical / pharmacy",
    "chemistry_materials": "Chemistry / materials", "physics_engineering": "Physics / engineering",
    "computer_science": "Computer science", "psych_social_econ_mgmt": "Social sciences / management",
    "mathematics_theory": "Mathematics / theory", "other_unmapped": "Other",
}
DETECTOR_ISSUES = {
    "image": "Image duplication or alteration", "spectra": "Image duplication or alteration", "statistic": "Data problem",
    "text": "Text overlap", "citation": "Referencing problem", "registration": "Methods or analysis error",
}
# Who found it. The two never mix: a notice is a journal's public finding, a check is this project's unreviewed flag.
SOURCE_NOTICE, SOURCE_SCREEN = "Published notice", "Our check"
# A paper we checked that already has a notice belongs to the notices: its own row gets view "both", which no view shows.
VIEWS = {"ours": ("ours",), "analysed": ("ours", "clean"), "clean": ("clean",), "notices": ("notices",)}
STATES = {
    "QUEUED": "Waiting to be read", "FETCHED": "Waiting to be checked", "SCREENED": "Checked", "NO_SIGNAL": "Nothing flagged", "CANDIDATE": "Flagged, awaiting second look",
    "AGENT_TRIAGED": "Flagged, not reviewed by a person", "HUMAN_REVIEWED": "Reviewed by a person", "DISMISSED": "Dismissed by a person", "EXTERNAL_REVIEWED": "Reviewed by an outside expert",
    "DISCLOSED_PRIVATE": "Sent to the authors and journal", "PUBLIC": "Public", "RESOLVED": "Resolved",
}
CLEARED = ("explained", "misread")  # second-look verdicts that take a flag out of the degree

# Degree of the issues reported for a paper: outcome + kind of evidence + extent, 0 to 6 points.
# It ranks what a notice reports about a paper. It says nothing about intent or about any person (S1, S2).
CONTENT_ISSUES = {"Image duplication or alteration", "Data problem", "Results unreliable", "Text overlap", "Duplicate publication", "Methods or analysis error"}
NEUTRAL_ISSUES = {"Publisher error", "Not stated", "No signal", "Not screened yet"}
OUTCOME_POINTS = {"Retraction": 2, "Expression of concern": 1, "Correction": 0, "Reinstatement": 0}
REVIEW_POINTS = {"HUMAN_REVIEWED": 1, "EXTERNAL_REVIEWED": 2, "DISCLOSED_PRIVATE": 2, "PUBLIC": 2, "RESOLVED": 2}
DEGREES = [(6, "Very high"), (5, "High"), (3, "Moderate"), (0, "Low")]


def degree(issues: list[str], places: int, outcome: str, outcome_points: int) -> dict[str, Any]:
    kinds = set(issues) - NEUTRAL_ISSUES
    evidence = 2 if kinds & CONTENT_ISSUES else 1 if kinds else 0
    extent = 2 if len(kinds) >= 4 or places >= 4 else 1 if len(kinds) >= 2 or places >= 2 else 0
    points = outcome_points + evidence + extent
    return {
        "degree": next(name for floor, name in DEGREES if points >= floor), "points": points,
        "degree_parts": [
            ["Outcome", outcome, outcome_points],
            ["Kind of issue", ["None stated", "Process or authorship", "Content of the paper"][evidence], evidence],
            ["Extent", f"{len(kinds)} issue type{'' if len(kinds) == 1 else 's'}, {places} place{'' if places == 1 else 's'} named", extent],
        ],
    }


# column -> (row key, is the value a list)
FACETS = {
    "degree": ("degree", False), "issue": ("issues", True), "where": ("places", True), "field": ("field", False), "tier": ("tier", False),
    "status": ("status", False), "source": ("source", False), "text": ("text", False),
    "checked": ("checked", False), "flagged_in": ("flagged_in", True),
}
PASS2_DB = Path.home() / "risdata" / "assets" / "pass2.db"  # pass-2 records live beside the archives
NOT_OURS = "Not our check"
TEXT_FILTERS = ("title", "journal", "institution")
SORTS = ("degree", "issue", "where", "title", "journal", "impact", "field", "institution", "tier", "year", "status", "date", "source", "text", "checked", "flagged_in")


def _rows(db: Path, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


class IssueStore:
    def __init__(self, issues_db: Path, pipeline_db: Path) -> None:
        self.issues_db, self.pipeline_db = issues_db, pipeline_db
        self._lock = threading.Lock()
        self._sig: Any = None
        self._data: list[dict[str, Any]] = []

    # ------------------------------------------------------------ rows

    def _signature(self) -> tuple[Any, ...]:
        sig = []
        for p in (self.issues_db, self.pipeline_db, Path(f"{self.pipeline_db}-wal"), PASS2_DB, Path(f"{PASS2_DB}-wal")):
            st = p.stat() if p.is_file() else None
            sig.append((st.st_mtime_ns, st.st_size) if st else None)
        return tuple(sig)

    def rows(self) -> list[dict[str, Any]]:
        with self._lock:
            sig = self._signature()
            if sig != self._sig:
                theirs = self._notice_rows()
                ours = self._screening_rows({**{r["doi"].lower(): r["key"] for r in theirs if r["doi"]}, **{r["_pmcid"]: r["key"] for r in theirs if r["_pmcid"]}})
                both = {r["also_notice"]: r for r in ours if r["view"] == "both"}
                for r in theirs:
                    if r["key"] in both:
                        r["also_ours"] = both[r["key"]]["key"] if both[r["key"]]["claim"] else ""
                self._data = theirs + ours
                self._sig = sig
            return self._data

    @staticmethod
    def _finish(r: dict[str, Any], extra: str = "") -> dict[str, Any]:
        r["_hay"] = " ".join(str(r[k]) for k in ("title", "doi", "journal", "institution", "where", "issue_text")).lower() + " " + extra.lower()
        r["_where"] = (r["located"] > 0, len(r["place_list"]) > 0, r["located"])
        return r

    def _notice_rows(self) -> list[dict[str, Any]]:
        if not self.issues_db.is_file():
            return []
        locs: dict[str, list[sqlite3.Row]] = {}
        for x in _rows(self.issues_db, "SELECT record_id, label, status, section_type, section FROM locations ORDER BY record_id, ord"):
            locs.setdefault(x["record_id"], []).append(x)
        out = []
        for r in _rows(self.issues_db, "SELECT * FROM records"):
            mine = locs.get(r["record_id"], [])
            issues = json.loads(r["issue_types_json"])
            out.append(self._finish({
                **degree(issues, len(mine), r["notice_type"], OUTCOME_POINTS.get(r["notice_type"], 0)),
                "key": f"rw:{r['record_id']}", "source": SOURCE_NOTICE, "title": r["title"], "doi": r["doi"], "journal": r["journal"], "impact": None,
                "publisher": r["publisher"], "view": "notices", "_pmcid": r["pmcid"], "claim": "", "also_notice": "", "also_ours": "", "year": r["year"], "field": FIELD_NAMES.get(r["field_profile"], "Other"), "tier": r["tier"],
                "institution": r["institution"], "issues": issues, "issue_text": ", ".join(issues), **self._places(mine),
                "status": r["notice_type"], "date": r["notice_date"], "text": "Full text" if r["has_text"] else "No open text",
                "checked": NOT_OURS, "flagged_in": [NOT_OURS], "flagged_in_text": NOT_OURS,
            }, " ".join(json.loads(r["reasons_json"])) + " " + (r["notice_text"] or "")))
        return out

    def _screening_rows(self, notices: dict[str, str]) -> list[dict[str, Any]]:
        found: dict[str, list[sqlite3.Row]] = {}
        for f in _rows(self.pipeline_db, "SELECT finding_id, paper_id, finding_type, location, source_context_json FROM findings ORDER BY tier, finding_id"):
            found.setdefault(f["paper_id"], []).append(f)
        pass2 = self._pass2_pids()
        idx = journal_impact.load()
        impact = lambda pid: idx["journals"][idx["papers"][pid]][1] if pid in idx["papers"] else None
        out = []
        for p in _rows(self.pipeline_db, "SELECT * FROM papers"):
            fs = found.get(p["paper_id"], [])
            ctx = [json.loads(f["source_context_json"] or "{}") for f in fs]
            standing = [f for f, c in zip(fs, ctx) if (c.get("second_look") or {}).get("verdict") not in CLEARED]
            issues = sorted({DETECTOR_ISSUES.get(f["finding_type"], "Not stated") for f in fs}) or [
                "No signal" if p["state"] == "NO_SIGNAL" else "Not screened yet"]
            labels = [f["location"] for f in fs if f["location"]]
            sections = list(dict.fromkeys(c["section_type"] for c in ctx if c.get("section_type")))
            status = "Flag explained on second look" if fs and not standing and p["state"] == "AGENT_TRIAGED" else STATES.get(p["state"], "Could not be checked")
            flagged_in = sorted({"Pass 2" if "-p2-" in f["finding_id"] else "Pass 1" for f in fs})
            if flagged_in == ["Pass 2"] and p["state"] == "CANDIDATE":
                status = "Flagged, not reviewed by a person"  # pass 2 is local only: no AI second look
            view = "both" if (notices.get((p["doi"] or "").lower()) or notices.get(p["paper_id"], "")) else "ours" if fs and p["state"] != "DISMISSED" else "clean" if p["state"] in ("NO_SIGNAL", "DISMISSED") else "unread"
            checked = "Not checked yet" if view == "unread" else "Passes 1 and 2" if p["paper_id"] in pass2 else "Pass 1 only"
            rated = degree(sorted({DETECTOR_ISSUES.get(f["finding_type"], "Not stated") for f in standing}), len(standing), status, REVIEW_POINTS.get(p["state"], 0))
            if not fs or p["state"] == "DISMISSED":
                rated = {"degree": "None" if p["state"] in ("NO_SIGNAL", "DISMISSED") else "Not rated", "points": -1, "degree_parts": []}
            out.append(self._finish({
                **rated,
                "key": f"ris:{p['paper_id']}", "source": SOURCE_SCREEN, "title": p["title"] or p["paper_id"], "doi": p["doi"], "journal": p["venue"] or "", "impact": impact(p["paper_id"]),
                "publisher": "", "view": "both" if (notice := notices.get((p["doi"] or "").lower()) or notices.get(p["paper_id"], "")) else "ours" if fs and p["state"] != "DISMISSED" else "clean" if p["state"] in ("NO_SIGNAL", "DISMISSED") else "unread",
                "claim": next((c["claim"] for f, c in zip(fs, ctx) if f in standing and c.get("claim")), ctx[0].get("claim", "") if ctx else ""), "also_notice": notice, "also_ours": "", "year": p["year"], "field": FIELD_NAMES.get(p["field_profile"], "Other"), "tier": p["tier"] or "Other",
                "institution": p["institution_name"] or "", "issues": issues, "issue_text": ", ".join(issues),
                "where": ", ".join(labels), "where_section": ", ".join(sections), "place_list": labels, "places": sections or [WHOLE],
                "located": len(labels), "status": status, "date": (p["screened_at"] or p["updated_at"] or "")[:10],
                "text": "Full text" if p["oa_source"] else "No open text",
                "checked": checked, "flagged_in": flagged_in or ["No flag"], "flagged_in_text": ", ".join(flagged_in) or "No flag",
            }, p["paper_id"] + " " + " ".join(c.get("claim", "") for c in ctx)))
        return out

    @staticmethod
    def _places(mine: list[sqlite3.Row]) -> dict[str, Any]:
        located = [x for x in mine if x["status"] == "located"]
        shown = located or mine
        sections = list(dict.fromkeys(x["section_type"] for x in located if x["section_type"]))
        if located:
            places = sections
        elif mine:
            places = ["Named, text not open" if any(x["status"] == "no_full_text" for x in mine) else "Named, not in text"]
        else:
            places = [WHOLE]
        return {
            "where": ", ".join(x["label"] for x in shown), "where_section": ", ".join(sections), "place_list": [x["label"] for x in shown],
            "places": places, "located": len(located),
        }

    # ------------------------------------------------------------ query

    def query(self, params: dict[str, list[str]]) -> dict[str, Any]:
        def one(k: str, d: str = "") -> str:
            return (params.get(k) or [d])[0].strip()

        sort = one("sort", "where")
        if sort not in SORTS:
            raise ValueError(f"Cannot sort by '{sort}'")
        words = one("q").lower().split()
        texts = {k: one(k).lower() for k in TEXT_FILTERS if one(k)}
        picks = {k: set(filter(None, "|".join(params[k]).split("|"))) for k in FACETS if params.get(k)}
        picks = {k: v for k, v in picks.items() if v}
        year = [int(one(k)) if one(k).isdigit() else None for k in ("year_min", "year_max")]
        date = [one("date_min"), one("date_max")]
        view = one("view", "ours")
        if view not in VIEWS:
            raise ValueError(f"Unknown view '{view}'")
        shown = VIEWS[view]
        views: Counter[str] = Counter()
        counts = {k: Counter() for k in FACETS}
        hits = []
        for r in self.rows():
            if words and not all(w in r["_hay"] for w in words):
                continue
            if texts and not all(v in (r[k] or "").lower() for k, v in texts.items()):
                continue
            if (year[0] and (r["year"] or 0) < year[0]) or (year[1] and (r["year"] or 9999) > year[1]):
                continue
            if (date[0] and (r["date"] or "") < date[0]) or (date[1] and (r["date"] or "9999")[:len(date[1])] > date[1]):
                continue
            failed = [k for k, want in picks.items() if not (want.intersection(r[FACETS[k][0]]) if FACETS[k][1] else r[FACETS[k][0]] in want)]
            if not failed:
                views[r["view"]] += 1
            if r["view"] not in shown:
                continue
            # Each column's counts answer "what would I get if I changed only this filter".
            if not failed:
                hits.append(r)
                for k, (col, many) in FACETS.items():
                    counts[k].update(r[col] if many else (r[col],))
            elif len(failed) == 1:
                col, many = FACETS[failed[0]]
                counts[failed[0]].update(r[col] if many else (r[col],))

        desc = one("order", "desc") != "asc"
        hits.sort(key=lambda r: r["title"].lower())
        hits.sort(key=lambda r: r["date"] or "", reverse=True)
        col = {"issue": "issue_text", "where": "_where", "degree": "points", "flagged_in": "flagged_in_text"}.get(sort, sort)
        if sort == "where":
            hits.sort(key=lambda r: r[col], reverse=desc)
        else:
            blank = [r for r in hits if r[col] in (None, "")]  # blanks stay last in both directions
            full = [r for r in hits if r[col] not in (None, "")]
            full.sort(key=lambda r: r[col] if isinstance(r[col], (int, float)) else r[col].lower(), reverse=desc)
            hits = full + blank

        offset = max(int(one("offset", "0") or 0), 0)
        limit = min(max(int(one("limit", "200") or 200), 1), 20000)
        return {
            "total": len(hits), "all": sum(r["view"] in shown for r in self.rows()), "offset": offset,
            "views": {k: sum(views[x] for x in parts) for k, parts in VIEWS.items()},
            "items": [{k: v for k, v in r.items() if k[0] != "_"} for r in hits[offset:offset + limit]],
            "facets": {k: sorted(c.items(), key=lambda kv: -kv[1]) for k, c in counts.items()},
        }

    def method(self) -> dict[str, Any]:
        """The rules and counts the methodology page shows, read from the code and data that produce the table."""
        rows = self.rows()
        notices = [r for r in rows if r["source"] == SOURCE_NOTICE]
        meta = {r["k"]: json.loads(r["v"]) for r in _rows(self.issues_db, "SELECT * FROM meta")} if self.issues_db.is_file() else {}
        by = {(r["status"], r["found_by"]): r["n"] for r in _rows(self.issues_db, "SELECT status, found_by, COUNT(*) AS n FROM locations GROUP BY 1, 2")} if meta else {}
        issues = Counter(i for r in notices for i in r["issues"])
        return {
            "built_utc": meta.get("built_utc", ""), "notices": len(notices), "image_notices": issues["Image duplication or alteration"], **self._own(rows),
            "with_notice_text": meta.get("with_notice_text", 0), "with_full_text": meta.get("with_full_text", 0), "papers_located": sum(r["located"] > 0 for r in notices),
            "places_named": by.get(("located", "notice"), 0), "places_ai": by.get(("located", "ai"), 0), "places_unresolved": sum(n for (s, _), n in by.items() if s != "located"),
            "degrees": [[name, floor, sum(r["degree"] == name for r in notices)] for floor, name in DEGREES],
            "outcomes": [[k, v] for k, v in OUTCOME_POINTS.items()],
            "issues": [[k, "Content of the paper" if k in CONTENT_ISSUES else "Not counted" if k in NEUTRAL_ISSUES else "Process or authorship", n] for k, n in issues.most_common()],
        }

    def _own(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Counts for this project's own screen."""
        everything = [r for r in rows if r["source"] == SOURCE_SCREEN]
        mine = [r for r in everything if r["view"] != "both"]  # papers with a notice are counted with the notices
        ids = {r["key"][4:] for r in mine}
        looks: Counter[str] = Counter()
        checks: dict[str, set[str]] = {}
        ran: Counter[str] = Counter()
        for f in _rows(self.pipeline_db, "SELECT paper_id, detector_name, source_context_json FROM findings"):
            if f["paper_id"] not in ids:
                continue
            looks[(json.loads(f["source_context_json"] or "{}").get("second_look") or {}).get("verdict", "waiting")] += 1
            checks.setdefault(f["detector_name"], set()).add(f["paper_id"])
        for p in _rows(self.pipeline_db, "SELECT paper_id, detectors_run_json FROM papers"):
            if p["paper_id"] not in ids:
                continue
            ran.update(json.loads(p["detectors_run_json"] or "[]"))
        done = sum(r["view"] in ("ours", "clean") for r in mine)
        rules = priority.ladder()
        ran["seeded_random_files"] = self._pass2_count()
        reached = {1: done, 2: ran["seeded_random"], 3: ran["number_mismatch"], 4: ran["seeded_random_files"]}
        frame = SRC_DIR.parent / "data" / "interim" / "frame_development.json.gz"
        valid = SRC_DIR.parent / "data" / "public" / "detector_validation.json"
        return {
            "ladder": [{**level, "papers": reached.get(level["level"], 0)} for level in rules["levels"]], **{f"w_{k}": v for k, v in rules["priority"].items()},
            "arxiv_listed": len(arxiv_source.frame()), "arxiv_screened": sum(r["view"] in ("ours", "clean") and r["key"].startswith("ris:arXiv:") for r in mine),
            "collected": len(everything), "overlap": len(everything) - len(mine), "overlap_flagged": sum(r["view"] == "both" and bool(r["claim"]) for r in everything),
            "own_degrees": [[name, sum(r["view"] == "ours" and r["degree"] == name for r in mine)] for _, name in DEGREES], "screened": done, "flagged": sum(r["view"] == "ours" for r in mine), "standing": sum(r["view"] == "ours" and r["status"] != "Flag explained on second look" for r in mine), "nothing_flagged": sum(r["view"] == "clean" for r in mine),
            "not_checked": len(mine) - done, "second_look": dict(looks), "frame": self._frame_size(frame), "person_reviewed": sum(r["status"] in list(STATES.values())[6:] for r in mine),
            "checks": [{"name": k, "flagged": len(checks.get(k, ())), "checked": n} for k, n in ran.most_common()],
            "validation": json.loads(valid.read_text()).get("detectors", {}) if valid.is_file() else {},
        }

    @staticmethod
    def _pass2_pids() -> set[str]:
        """Papers checked in pass 2 (their records are kept with the archives, in ~/risdata/assets/pass2.db)."""
        if not PASS2_DB.is_file():
            return set()
        try:
            return {r["pid"] for r in _rows(PASS2_DB, "SELECT DISTINCT pid FROM pass2 WHERE version != '' AND version NOT LIKE 'failed:%'")}
        except sqlite3.Error:
            return set()

    def _pass2_count(self) -> int:
        return len(self._pass2_pids())

    _frames: dict[tuple[str, int], int] = {}

    @classmethod
    def _frame_size(cls, path: Path) -> int:
        if not path.is_file():
            return 0
        key = (str(path), path.stat().st_mtime_ns)
        if key not in cls._frames:
            cls._frames[key] = sum(json.loads(gzip.decompress(path.read_bytes()))["months"].values())
        return cls._frames[key]

    # ------------------------------------------------------------ drill-down

    def detail(self, key: str) -> Optional[dict[str, Any]]:
        row = next((r for r in self.rows() if r["key"] == key), None)
        if not row:
            return None
        out = {k: v for k, v in row.items() if k[0] != "_"}
        out["doi_url"] = f"https://doi.org/{row['doi']}" if (row["doi"] or "").startswith("10.") else ""
        kind, _, rid = key.partition(":")
        if kind == "rw":
            r = _rows(self.issues_db, "SELECT * FROM records WHERE record_id = ?", (rid,))[0]
            notice_url = r["notice_source"] or (f"https://doi.org/{r['notice_doi']}" if (r["notice_doi"] or "").startswith("10.") else "")
            out.update(
                pmcid=r["pmcid"], reasons=json.loads(r["reasons_json"]), links=json.loads(r["links_json"]), notice_text=r["notice_text"],
                notice_url=notice_url, has_text=bool(r["has_text"]),
                locations=[{**{k: x[k] for k in ("label", "kind", "status", "block", "section", "section_type", "url")}, "by": x["found_by"], "quotes": json.loads(x["quotes_json"])}
                           for x in _rows(self.issues_db, "SELECT * FROM locations WHERE record_id = ? ORDER BY ord", (rid,))],
            )
        else:
            out.update(pmcid=rid if PAPER_RE.match(rid) else "", reasons=[], links=[], notice_text="", notice_url="", has_text=bool(row["doi"]) or bool(PAPER_RE.match(rid)), locations=self._screen_locations(rid))
        return out

    def _screen_locations(self, paper_id: str) -> list[dict[str, Any]]:
        locs = []
        for f in _rows(self.pipeline_db, "SELECT * FROM findings WHERE paper_id = ? ORDER BY tier, finding_id", (paper_id,)):
            ctx = json.loads(f["source_context_json"] or "{}")
            locs.append({
                "label": f["location"] or f["finding_type"], "kind": "finding", "status": "unresolved", "block": "", "section": "", "section_type": "",
                "url": ctx.get("oa_url", ""), "quotes": [ctx["quote"]] if ctx.get("quote") else [], "finding": {
                    "claim": ctx.get("claim", ""), "second_look": ctx.get("second_look"), "block": ctx.get("block", ""),
                    "id": f["finding_id"], "type": f["finding_type"], "detector": f["detector_name"], "version": f["detector_version"], "signal_tier": f["tier"],
                    "score": f["score"], "threshold": f["threshold"], "review": f["review_state"], "evidence": json.loads(f["evidence_json"] or "{}"),
                    "page": ctx.get("page"), "prereg": ctx.get("prereg_version", ""), "response": ctx.get("author_response", ""),
                },
            })
        return locs

    @staticmethod
    def _flagged_block(paper: Paper, loc: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The block a check flagged. The stored block is used only if it still holds the quoted words."""
        stored, quote = loc["finding"]["block"], normalise(loc["quotes"][0])[:60].lower() if loc["quotes"] else ""
        if not stored:
            return None
        block = next((b for b in paper.blocks if b["k"] == stored), None)
        if block and (block["t"] == "table" and block["label"] == loc["label"] or block["t"] == "p" and (loc["label"] == "Shared text" or quote in plain(block).lower())):
            return block
        if block and block["t"] == "table" and loc["finding"]["detector"] == "number_mismatch":
            return block
        return next((b for b in paper.blocks if b["t"] == "p" and quote and quote in plain(b).lower()), None)

    def text(self, key: str) -> Optional[dict[str, Any]]:
        """Full text of one paper with each named place resolved to a block. Fetches on first use when not cached."""
        d = self.detail(key)
        if d is None:
            return None
        pmcid = d["pmcid"]
        if not pmcid and key.startswith("ris:") and (d["doi"] or "").startswith("10."):
            try:
                pmcid = ids_to_pmcid([d["doi"]], "doi").get(d["doi"].lower(), "")
            except Exception:
                return {"available": False, "reason": "PubMed Central did not answer. Try again in a minute."}
        if not pmcid:
            return {"available": False, "reason": "PubMed Central has no copy of this paper."}
        try:
            art = load_article(pmcid, fetch=True)
        except Exception:
            return {"available": False, "reason": "PubMed Central did not answer. Try again in a minute."}
        paper = Paper(art, pmcid) if art is not None else None
        if not paper or not paper.has_text:
            return {"available": False, "reason": "PubMed Central holds this paper but does not release its full text."}
        resolved = []
        for loc in d["locations"]:
            if loc["kind"] == "finding" and (b := self._flagged_block(paper, loc)):
                loc = {**loc, "status": "located", "block": b["k"], "section": b["section"], "section_type": b["section_type"], "url": paper_url(pmcid) + (f"#{b['id']}" if b.get("id") else "")}
            elif loc["kind"] == "finding":
                hits = [h for m in extract_mentions(loc["label"]) if (h := paper.locate(m))["status"] == "located"]
                loc = {**loc, **(hits[0] if hits else {"status": "not_in_text"})}
            resolved.append(loc)
        return {"available": True, "pmcid": pmcid, "site": site_name(pmcid), "url": paper_url(pmcid), "blocks": paper.blocks, "locations": resolved}
