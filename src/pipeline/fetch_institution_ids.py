#!/usr/bin/env python3
"""Verify ROR v2 IDs (and attach/backfill OpenAlex IDs) for proposed Tier A/B/C institutions.

Outputs:
  - data/interim/ror_institutions_snapshot.json (verified ROR v2 lookup cache)
  - config/tiers.yaml (draft institution registry with ROR ID, OpenAlex ID, counts)
  - preregistration/sampling_plan.md (draft sampling plan for human approval; NOT frozen)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import yaml

MAILTO = "ris-india-research@users.noreply.github.com"
USER_AGENT = f"RIS-India/0.1 (mailto:{MAILTO})"

# Exact OpenAlex IDs & total works_count already observed live from api.openalex.org on 2026-12-14.
# Remaining institutions are marked `pending_openalex_key` until an OPENALEX_API_KEY is supplied
# (or daily IP budget resets) and backfilled via `--backfill-openalex`.
OBSERVED_OPENALEX: dict[str, tuple[str, int]] = {
    "Indian Institute of Science Bangalore": ("I59270414", 89253),
    "Indian Institute of Technology Madras": ("I24676775", 66962),
    "Indian Institute of Technology Delhi": ("I68891433", 71052),
    "Indian Institute of Technology Bombay": ("I162827531", 66441),
    "Indian Institute of Technology Kanpur": ("I94234084", 50742),
    "Indian Institute of Technology Kharagpur": ("I145894827", 71656),
    "All India Institute of Medical Sciences": ("I63739035", 78286),
    "Post Graduate Institute of Medical Education and Research": ("I45294948", 51159),
    "Jawaharlal Institute of Post Graduate Medical Education and Research": ("I61923386", 15725),
    "University of Delhi": ("I110166357", 85801),
    "Banaras Hindu University": ("I91357014", 65474),
    "Vellore Institute of Technology University": ("I876193797", 74814),
    "SRM Institute of Science and Technology": ("I145286018", 57605),
    "KIIT University": ("I67357951", 22340),
    "Symbiosis International University": ("I244572783", 22703),
    "Amity University": ("I191972202", 44143),
    "Saveetha University": ("I85461943", 71413),
    "Lovely Professional University": ("I110360157", 39513),
    "Siksha O Anusandhan University": ("I193073490", 21776),
    "Graphic Era University": ("I60054993", 21967),
    "Chitkara University": ("I74319210", 28104),
    "Shiv Nadar University": ("I26604189", 5991),
    "Chandigarh University": ("I101407740", 34128),
    "Ashoka University": ("I347237974", 2825),
    "Anna University, Chennai": ("I33585257", 42347),
    "Savitribai Phule Pune University": ("I878213199", 34713),
    "University of Calcutta": ("I106542073", 37663),
    "Panjab University": ("I51452335", 34646),
    "Aligarh Muslim University": ("I171210897", 41192),
    "Osmania University": ("I8975392", 19796),
    "University of Madras": ("I215927", 20266),
    "National Institute of Technology Tiruchirappalli": ("I122964287", 18415),
    "National Institute of Technology Rourkela": ("I16292982", 23328),
    "Cochin University of Science and Technology": ("I20497027", 17199),
    "National University of Singapore": ("I165932596", 276213),
    "Universidade de São Paulo": ("I17974374", 699228),
}

# Proposed institution candidates per §3 criteria (never selected by suspicion).
CANDIDATES = [
    # Tier A: Top public (INIs + top NIRF public entries)
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Science Bangalore", "country": "IN", "founded": 1909, "must_contain": ["Indian Institute of Science"], "rw_aliases": ["indian institute of science", "iisc"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Madras", "country": "IN", "founded": 1959, "must_contain": ["Technology Madras"], "rw_aliases": ["indian institute of technology madras", "iit madras"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Delhi", "country": "IN", "founded": 1961, "must_contain": ["Technology Delhi"], "rw_aliases": ["indian institute of technology delhi", "iit delhi"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Bombay", "country": "IN", "founded": 1958, "must_contain": ["Technology Bombay"], "rw_aliases": ["indian institute of technology bombay", "iit bombay"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Kanpur", "country": "IN", "founded": 1959, "must_contain": ["Technology Kanpur"], "rw_aliases": ["indian institute of technology kanpur", "iit kanpur"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Kharagpur", "country": "IN", "founded": 1951, "must_contain": ["Technology Kharagpur"], "rw_aliases": ["indian institute of technology kharagpur", "iit kharagpur"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Roorkee", "country": "IN", "founded": 1847, "must_contain": ["Technology Roorkee"], "rw_aliases": ["indian institute of technology roorkee", "iit roorkee"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Guwahati", "country": "IN", "founded": 1994, "must_contain": ["Technology Guwahati"], "rw_aliases": ["indian institute of technology guwahati", "iit guwahati"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Technology Hyderabad", "country": "IN", "founded": 2008, "must_contain": ["Technology Hyderabad"], "rw_aliases": ["indian institute of technology hyderabad", "iit hyderabad"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Science Education and Research Pune", "country": "IN", "founded": 2006, "must_contain": ["Science Education and Research Pune"], "rw_aliases": ["iiser pune", "science education and research pune"]},
    {"tier": "A", "group": "INI / NIRF Public", "query": "Indian Institute of Science Education and Research Kolkata", "country": "IN", "founded": 2006, "must_contain": ["Science Education and Research Kolkata"], "rw_aliases": ["iiser kolkata", "science education and research kolkata"]},
    {"tier": "A", "group": "INI / NIRF Medical", "query": "All India Institute of Medical Sciences", "country": "IN", "founded": 1956, "must_contain": ["All India Institute of Medical Sciences"], "exclude": ["Rishikesh", "Bhopal", "Jodhpur", "Patna", "Raipur", "Bhubaneswar", "Bibinagar", "Kalyani", "Mangalagiri", "Nagpur", "Bathinda", "Deoghar", "Gorakhpur", "Bilaspur", "Rajkot", "Guwahati", "Madurai", "Jammu"], "rw_aliases": ["all india institute of medical sciences", "aiims"]},
    {"tier": "A", "group": "INI / NIRF Medical", "query": "Post Graduate Institute of Medical Education and Research", "country": "IN", "founded": 1962, "must_contain": ["Post Graduate Institute of Medical"], "rw_aliases": ["pgimer", "post graduate institute of medical education"]},
    {"tier": "A", "group": "INI / NIRF Medical", "query": "Jawaharlal Institute of Post Graduate Medical Education and Research", "country": "IN", "founded": 1823, "must_contain": ["Jawaharlal Institute"], "rw_aliases": ["jipmer", "jawaharlal institute of post"]},
    {"tier": "A", "group": "INI / NIRF Pharmacy", "query": "National Institute of Pharmaceutical Education and Research", "country": "IN", "founded": 1998, "must_contain": ["Pharmaceutical Education and Research"], "exclude": ["Hyderabad", "Guwahati", "Ahmedabad", "Kolkata", "Raebareli", "Hajipur"], "rw_aliases": ["national institute of pharmaceutical education and research", "niper"]},
    {"tier": "A", "group": "NIRF Public Univ", "query": "University of Delhi", "country": "IN", "founded": 1922, "must_contain": ["University of Delhi"], "rw_aliases": ["university of delhi", "delhi university"]},
    {"tier": "A", "group": "NIRF Public Univ", "query": "Banaras Hindu University", "country": "IN", "founded": 1916, "must_contain": ["Banaras Hindu University"], "rw_aliases": ["banaras hindu university"]},
    {"tier": "A", "group": "NIRF Public Univ", "query": "Jadavpur University", "country": "IN", "founded": 1955, "must_contain": ["Jadavpur University"], "rw_aliases": ["jadavpur university"]},
    {"tier": "A", "group": "NIRF Public Univ", "query": "University of Hyderabad", "country": "IN", "founded": 1974, "must_contain": ["University of Hyderabad"], "rw_aliases": ["university of hyderabad"]},
    {"tier": "A", "group": "INI / Research", "query": "Tata Institute of Fundamental Research", "country": "IN", "founded": 1945, "must_contain": ["Tata Institute of Fundamental Research"], "rw_aliases": ["tata institute of fundamental research", "tifr"]},

    # Tier B: New / fast-growing high-budget private universities (deemed/founded ~2001–2014)
    {"tier": "B", "group": "Private (Deemed 2001–2004)", "query": "Vellore Institute of Technology University", "country": "IN", "founded": 2001, "must_contain": ["Vellore Institute of Technology"], "rw_aliases": ["vellore institute of technology", "vit university", "vit vellore"]},
    {"tier": "B", "group": "Private (Deemed 2001–2004)", "query": "SRM Institute of Science and Technology", "country": "IN", "founded": 2002, "must_contain": ["SRM Institute"], "rw_aliases": ["srm institute", "srm university"]},
    {"tier": "B", "group": "Private (Deemed 2001–2004)", "query": "Amrita Vishwa Vidyapeetham", "country": "IN", "founded": 2003, "must_contain": ["Amrita Vishwa Vidyapeetham"], "rw_aliases": ["amrita vishwa vidyapeetham", "amrita university"]},
    {"tier": "B", "group": "Private (Deemed 2001–2004)", "query": "KIIT University", "country": "IN", "founded": 2004, "must_contain": ["Kalinga Institute of Industrial Technology"], "alt_contain": ["KIIT"], "rw_aliases": ["kalinga institute of industrial technology", "kiit"]},
    {"tier": "B", "group": "Private (Deemed 2001–2004)", "query": "Symbiosis International University", "country": "IN", "founded": 2002, "must_contain": ["Symbiosis International"], "rw_aliases": ["symbiosis international"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Amity University", "country": "IN", "founded": 2005, "must_contain": ["Amity University"], "exclude": ["Gurugram", "Jaipur", "Gwalior", "Mumbai", "Kolkata", "Patna", "Raipur", "Ranchi", "Tashkent", "Dubai", "London", "Singapore", "Lucknow"], "rw_aliases": ["amity university"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Saveetha University", "country": "IN", "founded": 2005, "must_contain": ["Saveetha"], "rw_aliases": ["saveetha"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Lovely Professional University", "country": "IN", "founded": 2005, "must_contain": ["Lovely Professional"], "rw_aliases": ["lovely professional university"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Siksha O Anusandhan University", "country": "IN", "founded": 2007, "must_contain": ["Siksha"], "rw_aliases": ["siksha", "soa university"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Graphic Era University", "country": "IN", "founded": 2008, "must_contain": ["Graphic Era"], "exclude": ["Hill"], "rw_aliases": ["graphic era"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Chitkara University", "country": "IN", "founded": 2010, "must_contain": ["Chitkara University"], "exclude": ["Himachal"], "rw_aliases": ["chitkara university"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Shiv Nadar University", "country": "IN", "founded": 2011, "must_contain": ["Shiv Nadar"], "exclude": ["Chennai"], "rw_aliases": ["shiv nadar"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Chandigarh University", "country": "IN", "founded": 2012, "must_contain": ["Chandigarh University"], "exclude": ["Uttar Pradesh"], "rw_aliases": ["chandigarh university"]},
    {"tier": "B", "group": "Private (>=2005)", "query": "Ashoka University", "country": "IN", "founded": 2014, "must_contain": ["Ashoka University"], "rw_aliases": ["ashoka university"]},

    # Tier C1: Matched Indian comparator institutions (state universities & NITs)
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "Anna University, Chennai", "country": "IN", "founded": 1978, "must_contain": ["Anna University"], "rw_aliases": ["anna university"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "Savitribai Phule Pune University", "country": "IN", "founded": 1949, "must_contain": ["Savitribai Phule Pune"], "rw_aliases": ["savitribai phule pune", "university of pune"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "University of Calcutta", "country": "IN", "founded": 1857, "must_contain": ["University of Calcutta"], "rw_aliases": ["university of calcutta", "calcutta university"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "Panjab University", "country": "IN", "founded": 1882, "must_contain": ["Panjab University"], "rw_aliases": ["panjab university"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "Aligarh Muslim University", "country": "IN", "founded": 1875, "must_contain": ["Aligarh Muslim"], "rw_aliases": ["aligarh muslim university"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "Osmania University", "country": "IN", "founded": 1918, "must_contain": ["Osmania University"], "rw_aliases": ["osmania university"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "University of Madras", "country": "IN", "founded": 1857, "must_contain": ["University of Madras"], "rw_aliases": ["university of madras"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "National Institute of Technology Tiruchirappalli", "country": "IN", "founded": 1964, "must_contain": ["Tiruchirappalli"], "rw_aliases": ["nit tiruchirappalli", "national institute of technology tiruchirappalli"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "National Institute of Technology Rourkela", "country": "IN", "founded": 1961, "must_contain": ["Rourkela"], "rw_aliases": ["nit rourkela", "national institute of technology rourkela"]},
    {"tier": "C1", "group": "Matched Indian Public/NIT", "query": "Cochin University of Science and Technology", "country": "IN", "founded": 1971, "must_contain": ["Cochin University"], "rw_aliases": ["cochin university"]},

    # Tier C2: International reference comparators
    {"tier": "C2", "group": "International Reference", "query": "National University of Singapore", "country": "SG", "founded": 1905, "must_contain": ["National University of Singapore"], "rw_aliases": []},
    {"tier": "C2", "group": "International Reference", "query": "Universidade de São Paulo", "country": "BR", "founded": 1934, "must_contain": ["Universidade de"], "rw_aliases": []},
    {"tier": "C2", "group": "International Reference", "query": "University of Toronto", "country": "CA", "founded": 1827, "must_contain": ["University of Toronto"], "rw_aliases": []},
    {"tier": "C2", "group": "International Reference", "query": "Delft University of Technology", "country": "NL", "founded": 1842, "must_contain": ["Delft University"], "rw_aliases": []},
    {"tier": "C2", "group": "International Reference", "query": "University of Manchester", "country": "GB", "founded": 1824, "must_contain": ["University of Manchester"], "rw_aliases": []},
    {"tier": "C2", "group": "International Reference", "query": "Seoul National University", "country": "KR", "founded": 1946, "must_contain": ["Seoul National University"], "rw_aliases": []},
]


def _ror_names(item: dict) -> list[str]:
    return [n.get("value", "") for n in item.get("names", []) if n.get("value")]


def _ror_primary_name(item: dict) -> str:
    for n in item.get("names", []):
        if "ror_display" in (n.get("types") or []):
            return n["value"]
    names = _ror_names(item)
    return names[0] if names else ""


def _ror_country(item: dict) -> str:
    locs = item.get("locations") or []
    if locs:
        return (locs[0].get("geonames_details") or {}).get("country_code", "")
    return ""


def _lookup_ror(cand: dict) -> dict:
    q = urllib.parse.quote(cand["query"])
    url = f"https://api.ror.org/v2/organizations?query={q}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        items = json.loads(resp.read().decode("utf-8")).get("items", [])

    cc = cand["country"]
    excludes = [e.lower() for e in cand.get("exclude", [])]
    musts = [m.lower() for m in cand["must_contain"]]
    alts = [a.lower() for a in cand.get("alt_contain", [])]

    chosen = None
    for item in items:
        if _ror_country(item) != cc:
            continue
        all_names_joined = " | ".join(_ror_names(item)).lower()
        primary = _ror_primary_name(item).lower()
        ok = all(m in all_names_joined for m in musts) or (alts and all(a in all_names_joined for a in alts))
        if ok and not any(e in primary for e in excludes):
            chosen = item
            break

    if chosen is None:
        preview = [(_ror_primary_name(x), _ror_country(x)) for x in items[:5]]
        raise RuntimeError(f"No matching ROR org for {cand['query']!r} ({cc}); got {preview}")

    oa_id, oa_works = OBSERVED_OPENALEX.get(cand["query"], ("pending_openalex_key", None))
    return {
        "tier": cand["tier"],
        "group": cand["group"],
        "display_name": _ror_primary_name(chosen),
        "ror": chosen["id"],
        "ror_id": chosen["id"].replace("https://ror.org/", ""),
        "openalex_id": oa_id,
        "openalex_works_total": oa_works,
        "openalex_works_2015_2025": None,
        "country_code": _ror_country(chosen),
        "types": chosen.get("types") or [],
        "established_ror": chosen.get("established"),
        "founded_or_deemed_year": cand["founded"],
        "domains": chosen.get("domains") or [],
        "rw_aliases": cand["rw_aliases"],
    }


def _backfill_openalex(records: list[dict], api_key: str) -> None:
    """Backfill OpenAlex IDs and 2015–2025 works counts in 2 batch requests using an API key."""
    rors = [r["ror"] for r in records if r.get("ror")]
    by_ror: dict[str, dict] = {}
    for i in range(0, len(rors), 25):
        batch = "|".join(rors[i : i + 25])
        url = (
            f"https://api.openalex.org/institutions"
            f"?filter=ror:{urllib.parse.quote(batch)}&per-page=50&api_key={urllib.parse.quote(api_key)}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            for item in json.loads(resp.read().decode("utf-8")).get("results", []):
                if item.get("ror"):
                    by_ror[item["ror"]] = item
        time.sleep(0.2)

    for rec in records:
        oa = by_ror.get(rec["ror"])
        if not oa:
            continue
        rec["openalex_id"] = oa["id"].replace("https://openalex.org/", "")
        rec["openalex_works_total"] = oa.get("works_count")
        by_year = {int(y["year"]): int(y["works_count"]) for y in oa.get("counts_by_year", []) if y.get("year")}
        rec["openalex_works_2015_2025"] = sum(by_year.get(yr, 0) for yr in range(2015, 2026))


def _render_sampling_plan(records: list[dict], snapshot_date: str) -> str:
    n_oa_verified = sum(1 for r in records if str(r.get("openalex_id", "")).startswith("I"))
    n_oa_pending = len(records) - n_oa_verified

    def table_for(tier_code: str) -> str:
        rows = [r for r in records if r["tier"] == tier_code]
        lines = [
            "| Institution | Group | Founded / Deemed | ROR ID | OpenAlex ID | Domain | Total Works (OpenAlex) |",
            "|---|---|---:|---|---|---|---:|",
        ]
        for r in rows:
            oa_disp = f"`{r['openalex_id']}`" if str(r["openalex_id"]).startswith("I") else "`pending_openalex_key`"
            dom = r["domains"][0] if r["domains"] else "—"
            works = f"{r['openalex_works_total']:,}" if isinstance(r.get("openalex_works_total"), int) else "pending"
            lines.append(
                f"| {r['display_name']} | {r['group']} | {r['founded_or_deemed_year']} | "
                f"`{r['ror_id']}` | {oa_disp} | `{dom}` | {works} |"
            )
        return "\n".join(lines)

    return f"""# Pre-registration: Sampling Plan (RIS-India)

> **STATUS: DRAFT — FOR HUMAN APPROVAL (NOT FROZEN; DO NOT GIT-TAG YET)**
> **Verification Snapshot Date:** `{snapshot_date}` · **ROR v2 verified:** `{len(records)}/{len(records)}` · **OpenAlex IDs resolved:** `{n_oa_verified}/{len(records)}` (`{n_oa_pending}` awaiting `OPENALEX_API_KEY` backfill to avoid sharing the unauthenticated IP budget with `ScienceLedger`).

## 1. Selection Principles (Anti-Bias Charter)

1. **Zero suspicion selection:** Institutions are included strictly by objective public governance, NIRF ranking/INI status, founding/deemed timeline, or matched comparator rules — **never** by PubPeer comment volume, Retraction Watch counts, or news reports.
2. **Pre-registration before screening:** Once approved by the human (and remaining OpenAlex IDs backfilled via `--backfill-openalex`), this file and `config/tiers.yaml` will be frozen with a git tag (e.g., `prereg-sampling-v1`) before any real sample paper is screened.
3. **Interleaved processing order:** Once the pipeline stabilizes after the Gate G2 pilot, Tier A → Tier B → Tier C batches run concurrently/interleaved across identical detector versions so comparisons across tiers are never confounded by pipeline drift.
4. **Denominator & coverage accounting:** Every sampled work — including `NOT_SCREENED:<reason>` (`no_oa`, `no_figures`, `unsupported_field`, `fetch_blocked`, `non_english`) — stays logged in the denominator.

---

## 2. Proposed Institution Tiers

### Tier A — Top Public Institutions ({len([r for r in records if r['tier']=='A'])} institutions)
*Inclusion criteria:* Institutes of National Importance (IISc, IITs, IISERs, AIIMS, PGIMER, JIPMER, NIPER, TIFR) and top-ranked NIRF 2024 public Overall / Research / University / Medical / Pharmacy entries.

{table_for("A")}

### Tier B — New / Fast-Growing High-Budget Private Universities ({len([r for r in records if r['tier']=='B'])} institutions)
*Inclusion criteria:* Private / deemed universities with major research-reputation investment, fast-growing 2015–2025 output, and/or high NIRF placement. Note: includes 5 high-output institutions granted deemed status in 2001–2004 alongside 9 founded/deemed >=2005 (see Open Decisions §5).

{table_for("B")}

### Tier C1 — Matched Indian Comparators ({len([r for r in records if r['tier']=='C1'])} institutions)
*Inclusion criteria:* Public state universities and NITs matched on discipline mix and total output scale to provide domestic public baseline rates outside the Tier A / Tier B focus sets.

{table_for("C1")}

### Tier C2 — International Reference Comparators ({len([r for r in records if r['tier']=='C2'])} institutions)
*Inclusion criteria:* Large research-intensive public universities across Asia, Europe, North America, and Latin America screened with the exact same open-access pipeline and detector thresholds to anchor cross-national base rates.

{table_for("C2")}

---

## 3. Within-Institution Sampling Design

- **Publication window:** `2015-01-01` to `2025-12-31` (journal articles and conference papers indexed in OpenAlex with a valid DOI).
- **Primary stratified random sample:** Stratified by `field_profile × publication_year` (deterministic PRNG seed recorded at freeze). Target per institution × primary field cell: enough sampled papers to yield **`n >= 250` OA-screenable papers** wherever output allows (ensuring compliance with Safeguard S6's `n >= 200` minimum before showing institution-level rates).
- **Separate top-cited stratum:** Top 5% most-cited 2015–2025 papers per institution are also screened in full and **reported separately** from the stratified random sample so citation-weighted visibility never distorts random base-rate estimates.
- **Gate G2 Pilot (next step after G1):** 1 Tier A + 1 Tier B + 1 Tier C1 institution, `biomedical_life_sciences` profile, ~500 papers each (~1,500 total), human review of all candidates.

---

## 4. Expected Coverage Gaps
- Paywalled articles (`NOT_SCREENED: no OA`) are expected to skew coverage across years and publishers; OA rates will be published per tier × field × year alongside detection rates.
- `Mathematics / theory` has low detector coverage (`text_overlap_dup` only) and is reported as an explicit limitation.

---

## 5. Open Decisions Required from the Human Before Freeze
1. **Tier B founding/deemed cutoff year:** Keep the 2001–2004 deemed cohort (VIT, SRM, Amrita, KIIT, Symbiosis) in Tier B, or restrict Tier B strictly to `>= 2005` (moving 2001–2004 private universities to Tier C or a separate sensitivity stratum)?
2. **NIRF reference edition:** Confirm NIRF 2024 (or NIRF 2025 if finalized) as the frozen anchor edition.
3. **Older private peers:** Confirm whether pre-2000 private institutions (e.g., Manipal 1993, BITS Pilani 1964) belong in Tier C1 comparator or remain excluded.
4. **Tier C2 international set:** Approve the 6 reference universities or adjust regional balance.
5. **Pilot institutions for Gate G2:** Nominate the 1 Tier A + 1 Tier B + 1 Tier C1 institution for the 500-paper-each biomedical pilot.
6. **OpenAlex API Key:** Provide a free `OPENALEX_API_KEY` (`https://openalex.org/settings/api`, $1/day free) in `.env` and run `python3 main/src/pipeline/fetch_institution_ids.py --backfill-openalex` to resolve the remaining {n_oa_pending} OpenAlex IDs and 2015–2025 counts without colliding with `ScienceLedger`.
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Tier A/B/C ROR & OpenAlex IDs.")
    parser.add_argument("--backfill-openalex", action="store_true", help="Query OpenAlex using OPENALEX_API_KEY")
    args = parser.parse_args()

    main_dir = Path(__file__).resolve().parents[2]
    snapshot_path = main_dir / "data" / "interim" / "ror_institutions_snapshot.json"
    tiers_yaml_path = main_dir / "config" / "tiers.yaml"
    plan_md_path = main_dir / "preregistration" / "sampling_plan.md"

    snapshot_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if snapshot_path.is_file():
        cached = json.loads(snapshot_path.read_text(encoding="utf-8"))
        records = cached["institutions"]
        snapshot_date = cached.get("snapshot_date", snapshot_date)
    else:
        records = []
        for cand in CANDIDATES:
            records.append(_lookup_ror(cand))
            time.sleep(0.2)
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_text(
            json.dumps(
                {
                    "snapshot_date": snapshot_date,
                    "fetched_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "source": "https://api.ror.org/v2/organizations",
                    "institutions": records,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    if args.backfill_openalex:
        api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("Set OPENALEX_API_KEY in environment before running --backfill-openalex")
        _backfill_openalex(records, api_key)
        snapshot_path.write_text(
            json.dumps(
                {
                    "snapshot_date": snapshot_date,
                    "fetched_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "source": "https://api.ror.org/v2/organizations + OpenAlex backfill",
                    "institutions": records,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    tiers_doc = {
        "version": 0,
        "status": "draft_pending_approval",
        "snapshot_date": snapshot_date,
        "institutions": records,
    }
    tiers_yaml_path.write_text(yaml.safe_dump(tiers_doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    plan_md_path.write_text(_render_sampling_plan(records, snapshot_date), encoding="utf-8")

    raw_bytes = snapshot_path.read_bytes()
    sha = hashlib.sha256(raw_bytes).hexdigest()
    print(f"Verified {len(records)} ROR institutions -> {tiers_yaml_path} & {plan_md_path}")
    print(f"Snapshot {snapshot_path} ({len(raw_bytes)} bytes, sha256={sha})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
