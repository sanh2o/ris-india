#!/usr/bin/env python3
"""Pull Crossref Retraction Watch CSV and compute an aggregate-only India baseline.

Outputs:
  - data/raw/retraction_watch.csv (immutable private raw CSV; gitignored)
  - data/interim/rw_india_validation_index.json (private detector validation index, NO authors)
  - data/public/retraction_watch_india_baseline.json (S1–S9 safe aggregate-only counts)
  - data/public/retraction_watch_india_baseline.md (S1–S9 safe aggregate-only summary)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import yaml

RW_CSV_URL = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
USER_AGENT = "RIS-India/0.1 (mailto:ris-india-research@users.noreply.github.com)"

FIELD_PROFILES = (
    "biomedical_life_sciences",
    "clinical_pharmacy",
    "chemistry_materials",
    "physics_engineering",
    "computer_science",
    "psych_social_econ_mgmt",
    "mathematics_theory",
    "other_unmapped",
)

REASON_CATEGORIES = (
    "image_duplication_or_manipulation",
    "data_or_statistical_concern",
    "text_or_article_duplication",
    "paper_mill_or_peer_review_concern",
    "authorship_or_affiliation_concern",
    "ethics_or_methodology_other",
)


def map_subject_to_profile(subject_raw: str) -> str:
    """Map Retraction Watch semicolon-separated Subject tags to a RIS-India field profile."""
    s = (subject_raw or "").lower()
    if not s.strip():
        return "other_unmapped"
    if any(k in s for k in ("medicine", "pharmacology", "pharmacy", "nursing", "dentistry", "clinical", "epidemiology", "cardiology", "oncology", "psychiatry", "surgery", "obstetrics", "pediatrics", "radiology", "pathology", "(hsc)")):
        if any(k in s for k in ("biology - molecular", "biology - cellular", "genetics", "biochemistry", "microbiology", "immunology", "neuroscience", "(bls)")) and "medicine" not in s and "pharmacology" not in s and "clinical" not in s:
            return "biomedical_life_sciences"
        return "clinical_pharmacy"
    if any(k in s for k in ("(bls)", "biology", "biochemistry", "genetics", "microbiology", "immunology", "neuroscience", "agriculture", "botany", "zoology", "veterinary")):
        return "biomedical_life_sciences"
    if any(k in s for k in ("chemistry", "chemical engineering", "materials science", "nanotechnology", "polymer")):
        return "chemistry_materials"
    if any(k in s for k in ("computer science", "artificial intelligence", "information technology", "software")):
        return "computer_science"
    if any(k in s for k in ("mathematics", "statistics")) and "biostatistics" not in s:
        return "mathematics_theory"
    if any(k in s for k in ("physics", "engineering", "energy", "earth", "environmental", "astronomy", "geology", "(phy)", "(env)")):
        return "physics_engineering"
    if any(k in s for k in ("psychology", "social", "economics", "business", "management", "education", "finance", "humanities", "(soc)")):
        return "psych_social_econ_mgmt"
    return "other_unmapped"


def map_reasons(reason_raw: str) -> list[str]:
    """Map Retraction Watch Reason strings into S2-safe neutral evidence categories."""
    r = (reason_raw or "").lower()
    cats: list[str] = []
    if any(k in r for k in ("image", "duplication of image", "manipulation of images")):
        cats.append("image_duplication_or_manipulation")
    if any(k in r for k in ("data", "results", "statistical", "analysis", "unreliable", "error in")):
        cats.append("data_or_statistical_concern")
    if any(k in r for k in ("plagiarism", "duplication of article", "duplication of text", "self-plagiarism", "euphemisms for plagiarism", "salami")):
        cats.append("text_or_article_duplication")
    if any(k in r for k in ("paper mill", "peer review", "compromised", "random", "tortured", "rogue editor", "third party")):
        cats.append("paper_mill_or_peer_review_concern")
    if any(k in r for k in ("authorship", "affiliation", "forged authorship")):
        cats.append("authorship_or_affiliation_concern")
    if not cats:
        cats.append("ethics_or_methodology_other")
    return cats


def detector_families_for(reason_cats: list[str]) -> list[str]:
    fams: list[str] = []
    if "image_duplication_or_manipulation" in reason_cats:
        fams.append("image")
    if "data_or_statistical_concern" in reason_cats:
        fams.append("stats_data")
    if "text_or_article_duplication" in reason_cats:
        fams.append("plagiarism_duplication")
    if "paper_mill_or_peer_review_concern" in reason_cats:
        fams.append("paper_mill_text")
    return fams or ["other"]


def load_tier_aliases(tiers_path: Path) -> dict[str, list[str]]:
    """Load RW institution alias patterns grouped by tier bucket."""
    buckets = {"tier_a_proposed": [], "tier_b_proposed": [], "tier_c_indian_proposed": []}
    if not tiers_path.is_file():
        return buckets
    doc = yaml.safe_load(tiers_path.read_text(encoding="utf-8")) or {}
    for inst in doc.get("institutions", []):
        tier = inst.get("tier")
        aliases = [a.lower() for a in (inst.get("rw_aliases") or []) if a]
        if tier == "A":
            buckets["tier_a_proposed"].extend(aliases)
        elif tier == "B":
            buckets["tier_b_proposed"].extend(aliases)
        elif tier == "C1":
            buckets["tier_c_indian_proposed"].extend(aliases)
    return buckets


def match_tier_bucket(institution_raw: str, aliases_by_bucket: dict[str, list[str]]) -> str:
    """Match free-text RW Institution field to one of 4 aggregate tier buckets."""
    norm = re.sub(r"\s+", " ", (institution_raw or "").lower())
    for bucket in ("tier_a_proposed", "tier_b_proposed", "tier_c_indian_proposed"):
        for alias in aliases_by_bucket.get(bucket, []):
            if alias in norm:
                return bucket
    return "other_indian_institutions"


def parse_year(date_str: str) -> str:
    m = re.search(r"(\d{4})", date_str or "")
    return m.group(1) if m else "unknown"


def download_csv(dst: Path, force: bool = False) -> tuple[int, str]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.is_file() or force:
        req = urllib.request.Request(RW_CSV_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as resp, dst.open("wb") as out:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)
    h = hashlib.sha256()
    size = 0
    with dst.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Retraction Watch India baseline and validation index.")
    parser.add_argument("--force", action="store_true", help="Re-download retraction_watch.csv")
    args = parser.parse_args()

    main_dir = Path(__file__).resolve().parents[2]
    raw_csv = main_dir / "data" / "raw" / "retraction_watch.csv"
    val_index_path = main_dir / "data" / "interim" / "rw_india_validation_index.json"
    pub_json_path = main_dir / "data" / "public" / "retraction_watch_india_baseline.json"
    pub_md_path = main_dir / "data" / "public" / "retraction_watch_india_baseline.md"
    tiers_path = main_dir / "config" / "tiers.yaml"

    size_bytes, sha256 = download_csv(raw_csv, force=args.force)
    aliases_by_bucket = load_tier_aliases(tiers_path)

    total_global = 0
    india_rows: list[dict] = []
    with raw_csv.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            total_global += 1
            countries = [c.strip().lower() for c in (row.get("Country") or "").split(";")]
            if "india" in countries:
                india_rows.append(row)

    by_nature: Counter[str] = Counter()
    by_year: Counter[str] = Counter()
    by_tier: Counter[str] = Counter()
    by_field: Counter[str] = Counter()
    by_reason_cat: Counter[str] = Counter()
    tier_x_field: dict[str, Counter[str]] = defaultdict(Counter)
    tier_x_reason: dict[str, Counter[str]] = defaultdict(Counter)
    field_x_reason: dict[str, Counter[str]] = defaultdict(Counter)

    validation_by_family: dict[str, list[dict]] = defaultdict(list)

    for row in india_rows:
        nature = (row.get("RetractionNature") or "Unknown").strip() or "Unknown"
        year = parse_year(row.get("RetractionDate") or "")
        profile = map_subject_to_profile(row.get("Subject") or "")
        reason_cats = map_reasons(row.get("Reason") or "")
        tier_bucket = match_tier_bucket(row.get("Institution") or "", aliases_by_bucket)

        by_nature[nature] += 1
        by_year[year] += 1
        by_tier[tier_bucket] += 1
        by_field[profile] += 1
        tier_x_field[tier_bucket][profile] += 1
        for rc in reason_cats:
            by_reason_cat[rc] += 1
            tier_x_reason[tier_bucket][rc] += 1
            field_x_reason[profile][rc] += 1

        # Private validation record (explicitly omits Author!)
        val_rec = {
            "record_id": row.get("Record ID"),
            "original_paper_doi": row.get("OriginalPaperDOI"),
            "retraction_doi": row.get("RetractionDOI"),
            "original_paper_date": row.get("OriginalPaperDate"),
            "retraction_date": row.get("RetractionDate"),
            "retraction_nature": nature,
            "field_profile": profile,
            "tier_bucket": tier_bucket,
            "paywalled": row.get("Paywalled"),
            "reason_categories": reason_cats,
        }
        for fam in detector_families_for(reason_cats):
            validation_by_family[fam].append(val_rec)

    snapshot_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    val_index_path.parent.mkdir(parents=True, exist_ok=True)
    val_index_path.write_text(
        json.dumps(
            {
                "generated_utc": snapshot_utc,
                "source_csv_sha256": sha256,
                "total_global_records": total_global,
                "total_india_records": len(india_rows),
                "by_detector_family": {k: v for k, v in sorted(validation_by_family.items())},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    pub_payload = {
        "generated_utc": snapshot_utc,
        "source": "Crossref Retraction Watch dataset (open CSV)",
        "source_url": RW_CSV_URL,
        "source_sha256": sha256,
        "source_bytes": size_bytes,
        "caveat": (
            "Raw historical Retraction Watch record counts matched by Country=='India' and unnormalized "
            "affiliation strings. These are raw counts, NOT institution rates, and must not be compared "
            "without screening denominators."
        ),
        "total_global_records": total_global,
        "total_india_records": len(india_rows),
        "india_share_pct": round(100.0 * len(india_rows) / total_global, 2) if total_global else 0.0,
        "by_retraction_nature": dict(sorted(by_nature.items())),
        "by_retraction_year": dict(sorted(by_year.items())),
        "by_tier_bucket": dict(sorted(by_tier.items())),
        "by_field_profile": dict(sorted(by_field.items())),
        "by_reason_category_mentions": dict(sorted(by_reason_cat.items())),
        "tier_x_field_profile": {t: dict(sorted(c.items())) for t, c in sorted(tier_x_field.items())},
        "tier_x_reason_category": {t: dict(sorted(c.items())) for t, c in sorted(tier_x_reason.items())},
        "field_profile_x_reason_category": {f: dict(sorted(c.items())) for f, c in sorted(field_x_reason.items())},
        "validation_family_sizes": {k: len(v) for k, v in sorted(validation_by_family.items())},
    }
    pub_json_path.parent.mkdir(parents=True, exist_ok=True)
    pub_json_path.write_text(json.dumps(pub_payload, indent=2) + "\n", encoding="utf-8")

    # Render public-safe aggregate markdown summary
    md_lines = [
        "# Retraction Watch India Baseline (Aggregate Only)",
        "",
        f"> **Snapshot UTC:** `{snapshot_utc}` · **Source SHA-256:** `{sha256[:16]}...` ({size_bytes:,} bytes)",
        f"> **Global RW records:** {total_global:,} · **India-affiliated records:** {len(india_rows):,} ({pub_payload['india_share_pct']}%)",
        "",
        "> **Methodological caveat:** These are **raw historical record counts** (not screening rates) derived from Crossref's open Retraction Watch dataset using exact `Country == India` token matching and unnormalized free-text affiliation aliases. Per Safeguards S1–S3, no DOIs, titles, authors, or institution-level rates appear here.",
        "",
        "## 1. By Retraction Nature",
        "| Nature | Count |",
        "|---|---:|",
    ]
    for k, v in sorted(by_nature.items(), key=lambda kv: (-kv[1], kv[0])):
        md_lines.append(f"| {k} | {v:,} |")

    md_lines += ["", "## 2. By Tier Bucket (Aggregate Only)", "| Tier Bucket | Records |", "|---|---:|"]
    for t in ("tier_a_proposed", "tier_b_proposed", "tier_c_indian_proposed", "other_indian_institutions"):
        md_lines.append(f"| `{t}` | {by_tier.get(t, 0):,} |")

    md_lines += ["", "## 3. Tier Bucket × Field Profile", "| Tier Bucket | " + " | ".join(FIELD_PROFILES) + " |", "|---|" + "|".join(["---:"] * len(FIELD_PROFILES)) + "|"]
    for t in ("tier_a_proposed", "tier_b_proposed", "tier_c_indian_proposed", "other_indian_institutions"):
        vals = " | ".join(str(tier_x_field[t].get(fp, 0)) for fp in FIELD_PROFILES)
        md_lines.append(f"| `{t}` | {vals} |")

    md_lines += ["", "## 4. Tier Bucket × Reason Category (Multi-label Mentions)", "| Tier Bucket | " + " | ".join(REASON_CATEGORIES) + " |", "|---|" + "|".join(["---:"] * len(REASON_CATEGORIES)) + "|"]
    for t in ("tier_a_proposed", "tier_b_proposed", "tier_c_indian_proposed", "other_indian_institutions"):
        vals = " | ".join(str(tier_x_reason[t].get(rc, 0)) for rc in REASON_CATEGORIES)
        md_lines.append(f"| `{t}` | {vals} |")

    md_lines += ["", "## 5. Field Profile × Reason Category (Multi-label Mentions)", "| Field Profile | " + " | ".join(REASON_CATEGORIES) + " |", "|---|" + "|".join(["---:"] * len(REASON_CATEGORIES)) + "|"]
    for fp in FIELD_PROFILES:
        vals = " | ".join(str(field_x_reason[fp].get(rc, 0)) for rc in REASON_CATEGORIES)
        md_lines.append(f"| `{fp}` | {vals} |")

    md_lines += ["", "## 6. Private Detector Validation Set Sizes (Gate G1)", "| Detector Family | India RW Positive Records |", "|---|---:|"]
    for fam, recs in sorted(validation_by_family.items()):
        md_lines.append(f"| `{fam}` | {len(recs):,} |")

    pub_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"RW baseline complete: {len(india_rows)} India records out of {total_global} total (sha256={sha256[:12]}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
