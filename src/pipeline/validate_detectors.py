#!/usr/bin/env python3
"""Measure each detector on errors planted on purpose and on correct results, then write detectors/<name>/CARD.md.

Planted errors show what a detector can catch. Correct results, rounded the way papers round them, show how often it
flags something that is fine. Neither says how common real problems are. Uses cached papers only; --ai-usd pays for
the number_mismatch test.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import html
import json
import math
import random
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

MAIN_DIR = Path(__file__).resolve().parents[2]
for p in (str(MAIN_DIR / "src"), str(MAIN_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from detectors import count_percent, ratio_interval, seeded_random, retracted_reference, stats_recompute, text_overlap, tortured_phrases  # noqa: E402
from pipeline import ai_checks  # noqa: E402
from pipeline.paper_text import Paper, load_article  # noqa: E402

OUT = MAIN_DIR / "data" / "public" / "detector_validation.json"
N = 5000


def doc(text: str = "", table: list[list[str]] | None = None, caption: str = "") -> Any:
    blocks = [{"t": "p", "k": "b1", "html": html.escape(text), "section_type": "Results"}]
    if table:
        blocks.append({"t": "table", "k": "b2", "label": "Table 1", "caption": caption, "rows": table, "foot": ""})
    return SimpleNamespace(blocks=blocks, published=dt.date(2022, 1, 1), doi="", pmcid="PMC0")


def slip(rng: random.Random, s: str) -> str:
    """A typing slip: two neighbouring digits swapped, or one digit changed."""
    at = [i for i, c in enumerate(s) if c.isdigit()]
    while True:
        out = list(s)
        if rng.random() < 0.5 and len(at) > 1:
            i = rng.randrange(len(at) - 1)
            out[at[i]], out[at[i + 1]] = out[at[i + 1]], out[at[i]]
        else:
            out[rng.choice(at)] = rng.choice("0123456789")
        if "".join(out) != s:
            return "".join(out)


def rate(make: Callable[[random.Random, bool], Any], detector: Any, planted: bool, seed: int, n: int = N) -> list[int]:
    rng = random.Random(seed)
    hit = read = 0
    for _ in range(n):
        found, checked = detector.run(make(rng, planted))
        read += checked > 0
        hit += bool(found)
    return [hit, read]


def make_stat(rng: random.Random, planted: bool) -> Any:
    kind = rng.choice("tFcrz")
    d1, d2 = rng.randint(1, 6), rng.randint(8, 300)
    if kind == "t":
        s = f"{rng.uniform(0.1, 5):.2f}"; p = stats_recompute.p_t(float(s), d2); shown = f"t({d2}) = {s}"
    elif kind == "F":
        s = f"{rng.uniform(0.1, 9):.2f}"; p = stats_recompute.p_f(float(s), d1, d2); shown = f"F({d1}, {d2}) = {s}"
    elif kind == "c":
        s = f"{rng.uniform(0.1, 16):.2f}"; p = stats_recompute.p_chi2(float(s), d1); shown = f"χ2({d1}) = {s}"
    elif kind == "r":
        s = f"{rng.uniform(0.02, 0.6):.2f}"; r = float(s); p = stats_recompute.p_t(r * math.sqrt(d2 / (1 - r * r)), d2); shown = f"r({d2}) = {s}"
    else:
        s = f"{rng.uniform(0.1, 4.5):.2f}"; p = stats_recompute.p_z(float(s)); shown = f"z = {s}"
    if kind in "trz" and rng.random() < 0.1:
        p /= 2  # one-tailed
    if planted:  # the printed p belongs on the other side of 0.05
        p = rng.uniform(0.06, 0.9) if p < 0.05 else rng.uniform(0.001, 0.045)
    return doc(f"The groups were compared ({shown}, p {'< 0.001' if p < 0.001 else f'= {p:.3f}'}).")


def make_fraction(rng: random.Random, planted: bool) -> Any:
    total = rng.randint(12, 900); n = rng.randint(1, total); d = rng.choice((0, 1, 1, 2))
    pct = f"{100 * n / total:.{d}f}"
    return doc(f"The finding was present in {n}/{total} patients ({slip(rng, pct) if planted else pct}%) overall.")


def make_table(rng: random.Random, planted: bool) -> Any:
    a, b = rng.randint(20, 200), rng.randint(20, 200)
    rows = [["Characteristic", f"Group 1 (n = {a}), n (%)", f"Group 2 (n = {b}), n (%)"]]
    for i in range(12):
        row = [f"Item {i + 1}"]
        for size in (a, b):
            size = size - rng.choice((0, 0, 0, rng.randint(1, 9)))  # some answers missing
            n = rng.randint(1, size)
            row.append(f"{n} ({100 * n / size:.1f})")
        rows.append(row)
    if planted:
        for i in rng.sample(range(1, 13), 4):
            n, pct = rows[i][1][:-1].split(" (")
            rows[i][1] = f"{n} ({slip(rng, pct)})"
    return doc("", rows, "Baseline characteristics, n (%)")


def make_ratio(rng: random.Random, planted: bool) -> Any:
    while True:
        b, se = rng.uniform(-1.6, 1.6), rng.uniform(0.08, 0.6)
        est, lo, hi = (f"{math.exp(v):.2f}" for v in (b, b - 1.96 * se, b + 1.96 * se))
        p = ratio_interval.p_z(b / se)
        if float(lo) > 0:
            break
    if planted:
        if rng.random() < 0.5:
            est = f"{float(hi) * rng.uniform(1.1, 1.6) + 0.02:.2f}" if rng.random() < 0.5 else f"{float(lo) * rng.uniform(0.4, 0.85):.2f}"
        else:
            p = rng.uniform(0.06, 0.9) if p < 0.05 else rng.uniform(0.001, 0.045)
    return doc(f"The association was present (OR {est}, 95% CI {lo}-{hi}, p {'< 0.001' if p < 0.001 else f'= {p:.3f}'}).")


def random_columns(planted: bool, seed: int, n: int = 300) -> list[int]:
    """Tables with one printed column of 10 to 30 values: from a common seed, or from a seed nobody would guess."""
    rng, hit = random.Random(seed), 0
    for _ in range(n):
        make = seeded_random.SOURCES[rng.choice(list(seeded_random.SOURCES))][1]
        s = rng.choice((0, 1, 2, 10, 42, 100, 123, 1234, 2020, rng.randrange(10000))) if planted else rng.randrange(10**7, 10**9)
        z, at, dec, mu, sd = make(s, 256), rng.randrange(40), rng.choice((1, 2, 3)), rng.uniform(1, 200), rng.uniform(0.5, 30)
        rows = [["Sample", "Value"]] + [[f"S{i + 1}", f"{mu + sd * float(z[at + i]):.{dec}f}"] for i in range(rng.randrange(10, 31))]
        hit += bool(seeded_random.run(doc("", rows))[0])
    return [hit, n]


def cached(limit: int, seed: int) -> list[Paper]:
    """Papers from the development corpus that raised no flag."""
    c = sqlite3.connect(f"file:{MAIN_DIR / 'data/interim/ris_pipeline.db'}?mode=ro", uri=True)
    ids = [r[0] for r in c.execute("SELECT paper_id FROM papers WHERE state = 'NO_SIGNAL' ORDER BY paper_id")]
    random.Random(seed).shuffle(ids)
    return [Paper(a, i) for i in ids[:limit] if (a := load_article(i)) is not None]


def overlap_test() -> dict[str, Any]:
    papers = cached(400, 5)
    conn = sqlite3.connect(":memory:")
    by_id = {p.pmcid: p for p in papers}
    false = sum(bool(text_overlap.run(p, conn, by_id.get)[0]) for p in papers)
    rng, out = random.Random(6), {}
    for size in (200, 350, 600, 1000):
        hit = tried = 0
        for p in rng.sample(papers, 120):
            donor = rng.choice(papers)
            ws = [w for w, _ in text_overlap.words(donor)]
            if donor is p or len(ws) < size + 50:
                continue
            at = rng.randrange(len(ws) - size)
            q = copy.copy(p)
            q.pmcid, q.doi, q.blocks = "PMC0", "", p.blocks + [{"t": "p", "k": "bx", "html": " ".join(ws[at:at + size]), "section_type": "Discussion"}]
            conn.execute("SAVEPOINT s")
            others = {**by_id, "PMC0": q}
            found, _ = text_overlap.run(q, conn, lambda i: None if i == p.pmcid else others.get(i))
            conn.execute("ROLLBACK TO s")
            tried += 1
            hit += any(f.evidence["other_paper"] == donor.pmcid for f in found)
        out[f"{size} copied words"] = [hit, tried]
    return {"planted": out, "correct": [false, len(papers)]}


def mismatch_test(usd: float) -> dict[str, Any]:
    rng, budget, cases = random.Random(21), ai_checks.Budget(usd), []
    for p in cached(1500, 7):
        got = ai_checks.mismatch_input(p)
        if len(cases) >= 100 or not got:
            continue
        abstract, body, _ = got
        rest = ai_checks._NUM.findall(" ".join(body.values()))
        nums = [n for n in ai_checks._NUM.findall(abstract) if "." in n and n in rest and abstract.count(n) == 1]
        if not nums:
            continue
        n = rng.choice(nums)
        new = f"{float(n.replace(',', '')) * rng.choice((0.7, 1.35, 1.6)):.{len(n.partition('.')[2])}f}"
        block = next((b for b in p.blocks if b["t"] == "p" and b.get("section_type") == "Abstract" and n in b["html"]), None)
        if new == n or new in rest or not block:
            continue
        block["html"] = block["html"].replace(n, new, 1)
        cases.append((p, new))
    hit = asked = 0
    for p, new in cases:
        found = ai_checks.number_mismatch(p, budget)
        if found is not None:
            asked += 1
            hit += any(f.evidence["abstract_number"] == new for f in found)
    return {"planted": {"one abstract number changed": [hit, asked]}, "usd": round(budget.usd, 4)}


def notices_test() -> dict[str, Any]:
    """Tortured phrases and retracted references on papers that carry a published notice, as a real-world comparison."""
    c = sqlite3.connect(f"file:{MAIN_DIR / 'data/interim/rw_issues.db'}?mode=ro", uri=True)
    ids = [r[0] for r in c.execute("SELECT DISTINCT pmcid FROM records WHERE has_text = 1")]
    out = {d.NAME: 0 for d in (tortured_phrases, retracted_reference)}
    n = 0
    for i in ids:
        a = load_article(i)
        if a is None:
            continue
        p = Paper(a, i)
        n += 1
        for d in (tortured_phrases, retracted_reference):
            out[d.NAME] += bool(d.run(p)[0])
    return {k: [v, n] for k, v in out.items()}


def corpus() -> dict[str, list[int]]:
    """Flagged and checked papers so far in the development corpus, by detector and version."""
    c = sqlite3.connect(f"file:{MAIN_DIR / 'data/interim/ris_pipeline.db'}?mode=ro", uri=True)
    ran: dict[str, int] = {}
    for (v,) in c.execute("SELECT detector_versions_json FROM papers WHERE tier = 'Development'"):
        for name in json.loads(v):
            ran[name] = ran.get(name, 0) + 1
    hit = dict(c.execute("SELECT detector_name, COUNT(DISTINCT paper_id) FROM findings GROUP BY 1"))
    return {k: [hit.get(k, 0), n] for k, n in ran.items()}


def pct(x: list[int]) -> str:
    return f"{x[0]:,} of {x[1]:,} ({100 * x[0] / x[1]:.1f}%)" if x[1] else "not measured"


def card(name: str, module: Any, r: dict[str, Any]) -> None:
    seen = r.get("corpus", [0, 0])
    lines = [f"# {name} {module.VERSION}", "", "**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).",
             f"**Signal tier:** {module.TIER}", "", "## What it does", "", (module.__doc__ if name != ai_checks.NAME else "Reads the abstract against the results and tables, through OpenRouter (deepseek/deepseek-v4.1-flash), for the same quantity given two different values. An answer is kept only if both quotes are word for word in the paper, the numbers differ by more than rounding, and neither number appears where the other one should.").strip(), "", "## Measured performance", "",
             "| Test | Flagged |", "|---|---|"]
    lines += [f"| Planted: {k} | {pct(v)} |" for k, v in r.get("planted", {}).items()]
    if "correct" in r:
        lines.append(f"| Correct results, should not be flagged | {pct(r['correct'])} |")
    if "notices" in r:
        lines.append(f"| Papers that already carry a published notice | {pct(r['notices'])} |")
    lines.append(f"| Development corpus, papers flagged so far | {pct(seen)} |")
    if seen[1]:
        lines += ["", f"At 50,000 papers this rate would flag about {50000 * seen[0] / seen[1]:,.0f}. How many of those are real errors is unknown until people review a sample."]
    lines += ["", "## Limits", "", r["limits"], "", "Regenerate with `python3 src/pipeline/validate_detectors.py`."]
    (MAIN_DIR / "detectors" / name / "CARD.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


LIMITS = {
    "stats_recompute": "Reads only results written with their degrees of freedom, such as t(28) = 2.10, p = 0.04. Most biomedical papers do not print them that way, so coverage is low. A printed p on the right side of 0.05 is not flagged even if it is inexact.",
    "count_percent": "A percentage that some other total could explain is not flagged, so many real slips in tables are missed. Slips under one percentage point in text are ignored.",
    "ratio_interval": "Assumes the interval was worked out on the log scale, as is usual. Exact, profile or bootstrap intervals can differ, which is why a wide margin is required.",
    "retracted_reference": "Citing a retracted paper can be legitimate, for example in a review of retractions. Needs a DOI in the reference. Retractions less than a year before publication are ignored. No planted test: the match is an exact DOI lookup.",
    "tortured_phrases": "Short phrase list in English. Two different phrases are required, so a paper with one is not flagged. No planted test: the match is an exact phrase lookup.",
    "text_overlap": "Compares only with papers already in this corpus, so it finds very little while the corpus is small. Methods, references and statements are left out on purpose.",
    "seeded_random": "Tables only: it does not read points off a chart. Covers about 10,000 common seeds in R, Python, NumPy (old and new) and MATLAB rand, not MATLAB randn, Excel or SPSS. Misses reordered or hand-edited values, columns under 8 values, and most columns printed with two digits. A match shows where the numbers came from, not why: the authors may have left out that a table is an example or a simulation.",
    "number_mismatch": "The model reads at most about 13,000 characters of results and tables, and planted changes were large (30% or more). Real differences are often smaller. An abstract may use a different cut-off or subgroup without saying so.",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ai-usd", type=float, default=0.0)
    a = ap.parse_args()
    old = json.loads(OUT.read_text()).get("detectors", {}) if OUT.is_file() else {}
    res: dict[str, dict[str, Any]] = {
        "stats_recompute": {"planted": {"p moved across 0.05": rate(make_stat, stats_recompute, True, 1)}, "correct": rate(make_stat, stats_recompute, False, 2)},
        "count_percent": {"planted": {"digit slip in a text percentage": rate(make_fraction, count_percent, True, 3), "four digit slips in a table": rate(make_table, count_percent, True, 4)},
                          "correct": [x + y for x, y in zip(rate(make_fraction, count_percent, False, 5), rate(make_table, count_percent, False, 6))]},
        "ratio_interval": {"planted": {"ratio or p that does not fit": rate(make_ratio, ratio_interval, True, 7)}, "correct": rate(make_ratio, ratio_interval, False, 8)},
        "text_overlap": overlap_test(),
        "seeded_random": {"planted": {"column of 10 to 30 values from a common seed": random_columns(True, 11)}, "correct": random_columns(False, 12)},
        "number_mismatch": mismatch_test(a.ai_usd) if a.ai_usd else {k: v for k, v in old.get("number_mismatch", {}).items() if k in ("planted", "usd")},
    }
    for k, v in notices_test().items():
        res[k] = {"notices": v}
    modules = {d.NAME: d for d in (stats_recompute, count_percent, ratio_interval, retracted_reference, tortured_phrases, text_overlap, seeded_random, ai_checks)}
    seen = corpus()
    for k, m in modules.items():
        res[k].update(version=m.VERSION, tier=m.TIER, corpus=seen.get(k, [0, 0]), limits=LIMITS[k])
        (MAIN_DIR / "detectors" / k).mkdir(exist_ok=True)
        card(k, m, res[k])
        print(k, {x: y for x, y in res[k].items() if x != "limits"})
    OUT.write_text(json.dumps({"detectors": res}, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
