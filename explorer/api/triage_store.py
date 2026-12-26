"""Private owner-only triage data store for the RIS-India Explorer dashboard.

Reads:
  - ~/risdata/triage/shortlist.json (high-yield text/stat/PRNG papers)
  - ~/risdata/assets/figures.db (within-paper photograph matches + ~/risdata/assets/triage_thumbs/)
  - ~/risdata/assets/cross_figures.db (Phase 4 cross-paper photograph matches + ~/risdata/assets/cross_triage_thumbs/)
  - ~/risdata/triage/reviews.sqlite (private human review marks: confirm / dismiss / followup)

Never stores or exposes author names (Safeguard S1) and never touches `main/approvals/` or `main/docs/`.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

RISDATA = Path.home() / "risdata"
ASSETS_DIR = RISDATA / "assets"
TRIAGE_DIR = RISDATA / "triage"
FIGURES_DB = ASSETS_DIR / "figures.db"
CROSS_DB = ASSETS_DIR / "cross_figures.db"
ASSETS_DB = ASSETS_DIR / "assets.db"
WITHIN_THUMBS = ASSETS_DIR / "triage_thumbs"
CROSS_THUMBS = ASSETS_DIR / "cross_triage_thumbs"
SHORTLIST_JSON = TRIAGE_DIR / "shortlist.json"
REVIEWS_DB = TRIAGE_DIR / "reviews.sqlite"

SCHEME_RE = re.compile(r"\bscheme\b", re.I)
GA_RE = re.compile(r"ga\d|graphical|central illustration|\btoc\b|abstract", re.I)
VALID_VERDICTS = {"confirmed_issue", "dismissed_benign", "needs_followup", ""}


def _reviews_conn(db_path: Path = REVIEWS_DB) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS reviews (
            item_key TEXT PRIMARY KEY,
            verdict TEXT NOT NULL,
            note TEXT DEFAULT '',
            updated_at REAL NOT NULL
        )"""
    )
    return conn


def get_reviews(db_path: Path = REVIEWS_DB) -> dict[str, dict[str, Any]]:
    if not db_path.is_file():
        return {}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        return {
            r["item_key"]: {"verdict": r["verdict"], "note": r["note"], "updated_at": r["updated_at"]}
            for r in conn.execute("SELECT item_key, verdict, note, updated_at FROM reviews")
        }
    finally:
        conn.close()


def set_review(item_key: str, verdict: str, note: str = "", db_path: Path = REVIEWS_DB) -> dict[str, Any]:
    item_key = (item_key or "").strip()[:160]
    verdict = (verdict or "").strip()
    note = (note or "").strip()[:500]
    if not item_key:
        raise ValueError("Missing item_key")
    if verdict not in VALID_VERDICTS:
        raise ValueError(f"Invalid verdict: {verdict}")
    conn = _reviews_conn(db_path)
    try:
        now = time.time()
        if verdict == "":
            conn.execute("DELETE FROM reviews WHERE item_key = ?", (item_key,))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO reviews VALUES (?,?,?,?)",
                (item_key, verdict, note, now),
            )
        conn.commit()
        return {"ok": True, "item_key": item_key, "verdict": verdict, "note": note, "updated_at": now}
    finally:
        conn.close()


def _paper_meta(pipeline_db: Path, pids: set[str]) -> dict[str, dict[str, Any]]:
    if not pids or not pipeline_db.is_file():
        return {}
    conn = sqlite3.connect(f"file:{pipeline_db}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    out: dict[str, dict[str, Any]] = {}
    pid_list = list(pids)
    try:
        for i in range(0, len(pid_list), 500):
            chunk = pid_list[i:i + 500]
            ph = ",".join("?" for _ in chunk)
            for r in conn.execute(
                f"SELECT paper_id, title, venue, year, doi, field_profile FROM papers WHERE paper_id IN ({ph})",
                chunk,
            ):
                out[r["paper_id"]] = {
                    "title": r["title"] or "",
                    "journal": r["venue"] or "",
                    "year": r["year"],
                    "doi": r["doi"] or "",
                    "field": r["field_profile"] or "",
                }
    finally:
        conn.close()
    return out


def progress_summary() -> dict[str, Any]:
    out: dict[str, Any] = {
        "uploaded_packs": 0,
        "within_papers_checked": 0,
        "within_papers_flagged": 0,
        "within_thumbs_ready": len(list(WITHIN_THUMBS.glob("*.jpg"))) if WITHIN_THUMBS.is_dir() else 0,
        "cross_packs_indexed": 0,
        "cross_panels_indexed": 0,
        "cross_candidates_pending": 0,
        "cross_verified_pairs": 0,
        "cross_thumbs_ready": len(list(CROSS_THUMBS.glob("*.jpg"))) if CROSS_THUMBS.is_dir() else 0,
    }
    if ASSETS_DB.is_file():
        c = sqlite3.connect(f"file:{ASSETS_DB}?mode=ro", uri=True, timeout=10)
        try:
            out["uploaded_packs"] = c.execute("SELECT COUNT(*) FROM packs WHERE state='uploaded'").fetchone()[0]
        finally:
            c.close()
    if FIGURES_DB.is_file():
        c = sqlite3.connect(f"file:{FIGURES_DB}?mode=ro", uri=True, timeout=10)
        try:
            out["within_papers_checked"] = c.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
            out["within_papers_flagged"] = c.execute("SELECT COUNT(*) FROM papers WHERE flags > 0").fetchone()[0]
        finally:
            c.close()
    if CROSS_DB.is_file():
        c = sqlite3.connect(f"file:{CROSS_DB}?mode=ro", uri=True, timeout=10)
        try:
            out["cross_packs_indexed"] = c.execute("SELECT COUNT(*) FROM archives").fetchone()[0]
            out["cross_panels_indexed"] = c.execute("SELECT COUNT(*) FROM panels").fetchone()[0]
            out["cross_candidates_pending"] = c.execute("SELECT COUNT(*) FROM candidates WHERE status='pending'").fetchone()[0]
            out["cross_verified_pairs"] = c.execute("SELECT COUNT(*) FROM verified").fetchone()[0]
        except sqlite3.Error:
            pass
        finally:
            c.close()
    return out


def load_shortlist(reviews: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not SHORTLIST_JSON.is_file():
        return {"generated_utc": "", "total_shortlisted": 0, "bucket_counts": {}, "items": []}
    doc = json.loads(SHORTLIST_JSON.read_text(encoding="utf-8"))
    for it in doc.get("items", []):
        k = f"shortlist:{it['paper_id']}"
        it["item_key"] = k
        it["review"] = reviews.get(k) or {"verdict": "", "note": ""}
    return doc


def load_within_figures(
    pipeline_db: Path,
    reviews: dict[str, dict[str, Any]],
    limit: int = 250,
    only_with_thumb: bool = False,
    field: str = "",
) -> dict[str, Any]:
    if not FIGURES_DB.is_file():
        return {"total_clean": 0, "items": []}
    conn = sqlite3.connect(f"file:{FIGURES_DB}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    per_pid: dict[str, list[dict[str, Any]]] = {}
    try:
        for r in conn.execute("SELECT pid, label, claim, ncc, evidence_json FROM matches WHERE status = 'flag' ORDER BY ncc DESC"):
            ev = json.loads(r["evidence_json"] or "{}")
            lbl = r["label"] or ""
            fa = (ev.get("a") or {}).get("file", "")
            fb = (ev.get("b") or {}).get("file", "")
            if SCHEME_RE.search(lbl) or GA_RE.search(f"{lbl} {fa} {fb}") or ev.get("rule_out"):
                continue
            grain = float(ev.get("grain") or 0)
            overlap = float(ev.get("overlap") or 0)
            turned = float(ev.get("turned") or 0)
            diff_fig = " and " in lbl
            one_panel = bool(ev.get("one_panel"))
            ncc = float(r["ncc"] or 0)
            if not (grain >= 1.2 and overlap >= 0.20 and (abs(turned) > 3.0 or diff_fig or one_panel or ncc >= 0.97)):
                continue
            lst = per_pid.setdefault(r["pid"], [])
            if len(lst) < 3:
                lst.append(
                    {
                        "label": lbl,
                        "claim": r["claim"] or "",
                        "ncc": round(ncc, 4),
                        "grain": grain,
                        "overlap": overlap,
                        "turned": turned,
                        "mirrored": bool(ev.get("mirrored")),
                        "diff_fig": diff_fig,
                        "one_panel": one_panel,
                    }
                )
    finally:
        conn.close()

    meta = _paper_meta(pipeline_db, set(per_pid))
    thumbs_set = {p.name for p in WITHIN_THUMBS.glob("*.jpg")} if WITHIN_THUMBS.is_dir() else set()

    items: list[dict[str, Any]] = []
    for pid, matches in per_pid.items():
        pm = meta.get(pid, {})
        if field and pm.get("field") != field:
            continue
        thumbs = [f"{pid}_{i}.jpg" for i in range(1, len(matches) + 1) if f"{pid}_{i}.jpg" in thumbs_set]
        if only_with_thumb and not thumbs:
            continue
        top = matches[0]
        # Rank higher: has thumbnail, rotated/mirrored/cross-figure, biomedical/clinical, high NCC
        rank = (
            (100 if thumbs else 0)
            + (20 if abs(top["turned"]) > 3.0 or top["mirrored"] else 0)
            + (15 if top["diff_fig"] else 0)
            + (10 if pm.get("field") in ("biomedical_life_sciences", "clinical_pharmacy") else 0)
            + top["ncc"] * 10
        )
        k = f"within:{pid}"
        items.append(
            {
                "item_key": k,
                "paper_id": pid,
                "pmc_url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pid}/",
                "title": pm.get("title", ""),
                "journal": pm.get("journal", ""),
                "year": pm.get("year"),
                "field": pm.get("field", ""),
                "n_matches": len(matches),
                "top_ncc": top["ncc"],
                "top_label": top["label"],
                "top_claim": top["claim"],
                "turned": top["turned"],
                "mirrored": top["mirrored"],
                "diff_fig": top["diff_fig"],
                "thumbs": thumbs,
                "rank": round(rank, 2),
                "review": reviews.get(k) or {"verdict": "", "note": ""},
            }
        )
    items.sort(key=lambda x: (-x["rank"], x["paper_id"]))
    return {"total_clean": len(items), "items": items[:limit]}


def load_cross_figures(pipeline_db: Path, reviews: dict[str, dict[str, Any]], limit: int = 250) -> dict[str, Any]:
    if not CROSS_DB.is_file():
        return {"total_verified": 0, "items": []}
    conn = sqlite3.connect(f"file:{CROSS_DB}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM verified ORDER BY ncc DESC, inliers DESC LIMIT ?",
            (limit,),
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM verified").fetchone()[0]
    except sqlite3.Error:
        return {"total_verified": 0, "items": []}
    finally:
        conn.close()

    pids = {r["pid_a"] for r in rows} | {r["pid_b"] for r in rows}
    meta = _paper_meta(pipeline_db, pids)
    items = []
    for r in rows:
        ma = meta.get(r["pid_a"], {})
        mb = meta.get(r["pid_b"], {})
        k = f"cross:{r['panel_a']}:{r['panel_b']}"
        items.append(
            {
                "item_key": k,
                "pid_a": r["pid_a"],
                "pid_b": r["pid_b"],
                "url_a": f"https://pmc.ncbi.nlm.nih.gov/articles/{r['pid_a']}/",
                "url_b": f"https://pmc.ncbi.nlm.nih.gov/articles/{r['pid_b']}/",
                "title_a": ma.get("title", ""),
                "title_b": mb.get("title", ""),
                "journal_a": ma.get("journal", ""),
                "journal_b": mb.get("journal", ""),
                "year_a": ma.get("year"),
                "year_b": mb.get("year"),
                "label_a": r["label_a"],
                "label_b": r["label_b"],
                "ncc": round(float(r["ncc"]), 4),
                "cosine": round(float(r["cosine"] or 0), 4),
                "inliers": r["inliers"],
                "turned": r["turned"],
                "mirrored": bool(r["mirrored"]),
                "grain": r["grain"],
                "thumb": r["thumb"] or "",
                "review": reviews.get(k) or {"verdict": "", "note": ""},
            }
        )
    return {"total_verified": total, "items": items}


def resolve_thumb(kind: str, filename: str) -> Optional[Path]:
    if not filename or "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".jpg"):
        return None
    base = WITHIN_THUMBS if kind == "within" else CROSS_THUMBS if kind == "cross" else None
    if base is None:
        return None
    p = (base / filename).resolve()
    if p.parent != base.resolve() or not p.is_file():
        return None
    return p
