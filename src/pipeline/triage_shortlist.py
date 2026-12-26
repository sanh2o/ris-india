#!/usr/bin/env python3
"""Build a private, high-yield human-review shortlist from RIS-India's existing databases.

Reads `main/data/interim/ris_pipeline.db`, `main/data/interim/rw_issues.db`, and
`~/risdata/assets/figures.db` (all read-only) and writes a deduplicated, ranked shortlist
of the highest-signal papers into `~/risdata/triage/` (strictly private, outside git and
outside `main/docs/`). Contains no author names (Safeguard S1) and no intent claims (S2).

Usage:
    python3 main/src/pipeline/triage_shortlist.py
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAIN_DIR = Path(__file__).resolve().parents[2]
for _p in (str(MAIN_DIR), str(MAIN_DIR / "src"), str(MAIN_DIR / "explorer" / "api")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from issues import CLEARED, SOURCE_SCREEN, IssueStore  # noqa: E402

RISDATA = Path.home() / "risdata"
FIGURES_DB = RISDATA / "assets" / "figures.db"
OUT_DIR = RISDATA / "triage"
NAME_LISTS = re.compile(r"investigator|affiliation|collaborat|consorti|contributor|author|study group", re.I)
SCHEME_RE = re.compile(r"\bscheme\b", re.I)
GA_RE = re.compile(r"ga\d|graphical|central illustration|\btoc\b|abstract", re.I)


def clean_figure_flags(figures_db: Path) -> dict[str, list[dict[str, Any]]]:
    """Return high-confidence clean within-paper photo matches per paper_id."""
    if not figures_db.is_file():
        return {}
    conn = sqlite3.connect(f"file:{figures_db}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        for r in conn.execute(
            "SELECT pid, label, claim, ncc, evidence_json FROM matches WHERE status = 'flag' ORDER BY ncc DESC"
        ):
            ev = json.loads(r["evidence_json"] or "{}")
            lbl = r["label"] or ""
            fa = (ev.get("a") or {}).get("file", "")
            fb = (ev.get("b") or {}).get("file", "")
            if SCHEME_RE.search(lbl) or GA_RE.search(f"{lbl} {fa} {fb}"):
                continue
            if ev.get("rule_out"):
                continue
            grain = float(ev.get("grain") or 0)
            overlap = float(ev.get("overlap") or 0)
            turned = abs(float(ev.get("turned") or 0)) > 3.0
            diff_fig = " and " in lbl
            one_panel = bool(ev.get("one_panel"))
            if grain >= 1.2 and overlap >= 0.20 and (turned or diff_fig or one_panel or float(r["ncc"] or 0) >= 0.97):
                out[r["pid"]].append(
                    {
                        "label": lbl,
                        "claim": r["claim"],
                        "ncc": round(float(r["ncc"] or 0), 4),
                        "grain": grain,
                        "overlap": overlap,
                        "turned": float(ev.get("turned") or 0),
                        "mirrored": bool(ev.get("mirrored")),
                        "one_panel": one_panel,
                        "diff_fig": diff_fig,
                        "a": ev.get("a"),
                        "b": ev.get("b"),
                    }
                )
    finally:
        conn.close()
    return out


def build_shortlist(
    pipeline_db: Path = MAIN_DIR / "data" / "interim" / "ris_pipeline.db",
    issues_db: Path = MAIN_DIR / "data" / "interim" / "rw_issues.db",
    figures_db: Path = FIGURES_DB,
) -> dict[str, Any]:
    store = IssueStore(issues_db, pipeline_db)
    ours_rows = {
        r["key"][4:]: r
        for r in store.rows()
        if r["source"] == SOURCE_SCREEN and r["view"] == "ours"
    }

    conn = sqlite3.connect(f"file:{pipeline_db}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    findings_by_pid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        for f in conn.execute(
            "SELECT finding_id, paper_id, finding_type, detector_name, tier, score, threshold, location, evidence_json, source_context_json "
            "FROM findings ORDER BY paper_id, finding_id"
        ):
            pid = f["paper_id"]
            if pid not in ours_rows:
                continue
            ctx = json.loads(f["source_context_json"] or "{}")
            verdict = (ctx.get("second_look") or {}).get("verdict")
            if verdict in CLEARED:
                continue
            section = ctx.get("section") or ""
            if f["detector_name"] == "text_overlap" and (not section or NAME_LISTS.search(section.split(" › ")[-1])):
                continue
            findings_by_pid[pid].append(
                {
                    "finding_id": f["finding_id"],
                    "detector": f["detector_name"],
                    "location": f["location"],
                    "score": f["score"],
                    "claim": ctx.get("claim", ""),
                    "section": section,
                    "verdict": verdict or "awaiting",
                    "evidence": json.loads(f["evidence_json"] or "{}"),
                }
            )
    finally:
        conn.close()

    fig_clean = clean_figure_flags(figures_db)

    items: list[dict[str, Any]] = []
    tier_counts: Counter[str] = Counter()

    for pid, r in ours_rows.items():
        fs = findings_by_pid.get(pid, [])
        if not fs:
            continue
        by_det: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in fs:
            by_det[f["detector"]].append(f)

        prng_n = len(by_det.get("seeded_random", [])) + len(by_det.get("seeded_random_files", []))
        stats_n = len(by_det.get("stats_recompute", []))
        tortured_n = len(by_det.get("tortured_phrases", []))
        ratio_n = len(by_det.get("ratio_interval", []))
        overlap_words = max((int(f["evidence"].get("words") or f["score"] or 0) for f in by_det.get("text_overlap", [])), default=0)
        fig_hits = fig_clean.get(pid, [])

        buckets: list[str] = []
        priority = 0

        if prng_n > 0:
            buckets.append("1A_PRNG_SEED_MATCH")
            priority = max(priority, 100)
        if stats_n >= 5:
            buckets.append("1B_SYSTEMIC_STATS_FAILURE")
            priority = max(priority, 90 + min(stats_n, 50) * 0.1)
        if tortured_n >= 2:
            buckets.append("1C_TORTURED_PHRASES")
            priority = max(priority, 85 + min(tortured_n, 10) * 0.5)
        if ratio_n >= 3:
            buckets.append("1D_PERVASIVE_RATIO_CI")
            priority = max(priority, 80 + min(ratio_n, 20) * 0.2)
        if overlap_words >= 250 and pid.startswith("PMC"):
            buckets.append("1E_TEXT_OVERLAP_250W")
            priority = max(priority, 75 + min(overlap_words, 2000) * 0.001)
        if fig_hits and (r["points"] >= 3 or len(by_det) >= 2):
            buckets.append("1F_TEXT_PLUS_FIGURE_REUSE")
            priority = max(priority, 88)
        elif r["points"] == 4 and len(set(by_det) - {"retracted_reference"}) >= 2:
            buckets.append("1F_MULTI_DETECTOR_4PT")
            priority = max(priority, 72)

        if not buckets:
            continue

        for b in buckets:
            tier_counts[b] += 1

        top_claims = [f["claim"] for f in fs[:3] if f["claim"]]
        if fig_hits:
            top_claims.append(f"[Private figure check: {len(fig_hits)} clean photo match(es), max NCC={fig_hits[0]['ncc']}] {fig_hits[0]['claim']}")

        items.append(
            {
                "paper_id": pid,
                "pmc_url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pid}/" if pid.startswith("PMC") else f"https://arxiv.org/abs/{pid.replace('arXiv:', '')}",
                "doi": r["doi"] or "",
                "year": r["year"],
                "journal": r["journal"] or "",
                "field": r["field"] or "",
                "title": r["title"] or "",
                "points": r["points"],
                "degree": r["degree"],
                "status": r["status"],
                "priority_score": round(priority, 2),
                "buckets": buckets,
                "detectors": {k: len(v) for k, v in sorted(by_det.items())},
                "clean_figure_matches": len(fig_hits),
                "max_figure_ncc": fig_hits[0]["ncc"] if fig_hits else None,
                "summary_claims": " | ".join(top_claims)[:700],
            }
        )

    items.sort(key=lambda x: (-x["priority_score"], -x["points"], x["paper_id"]))
    return {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_shortlisted": len(items),
        "bucket_counts": dict(sorted(tier_counts.items())),
        "clean_figure_candidate_papers_total": len(fig_clean),
        "items": items,
    }


def write_outputs(doc: dict[str, Any], out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "shortlist.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")

    with (out_dir / "shortlist.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["priority_score", "buckets", "paper_id", "pmc_url", "doi", "year", "journal", "field", "points", "detectors", "clean_figure_matches", "max_figure_ncc", "title", "summary_claims"])
        for it in doc["items"]:
            w.writerow([
                it["priority_score"],
                "; ".join(it["buckets"]),
                it["paper_id"],
                it["pmc_url"],
                it["doi"],
                it["year"],
                it["journal"],
                it["field"],
                it["points"],
                json.dumps(it["detectors"]),
                it["clean_figure_matches"],
                it["max_figure_ncc"] or "",
                it["title"],
                it["summary_claims"],
            ])

    lines = [
        "# RIS-India High-Yield Private Review Shortlist",
        f"_Generated {doc['generated_utc']} · {doc['total_shortlisted']} papers · {doc['clean_figure_candidate_papers_total']} clean within-paper figure-reuse papers in `figures.db`_\n",
        "## Bucket Counts",
    ]
    for b, c in doc["bucket_counts"].items():
        lines.append(f"- **{b}**: {c} papers")
    lines.append("\n## Ranked Papers\n")
    lines.append("| # | Bucket(s) | Paper | Year | Journal | Detectors | Fig | Summary |")
    lines.append("|---:|---|---|---:|---|---|---:|---|")
    for idx, it in enumerate(doc["items"], 1):
        dets = ", ".join(f"{k}({v})" for k, v in it["detectors"].items())
        bstr = ", ".join(b.split("_", 1)[0] for b in it["buckets"])
        j = it["journal"].replace("|", "\\|")[:34]
        s = it["summary_claims"].replace("|", "\\|").replace("\n", " ")[:240]
        lines.append(f"| {idx} | {bstr} | [{it['paper_id']}]({it['pmc_url']}) | {it['year'] or ''} | {j} | {dets} | {it['clean_figure_matches']} | {s} |")
    (out_dir / "shortlist.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    doc = build_shortlist()
    write_outputs(doc)
    print(json.dumps({k: v for k, v in doc.items() if k != "items"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
