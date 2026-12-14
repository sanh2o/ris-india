"""Check counts against the percentages printed beside them.

Text:   "12/45 (26.7%)" and "12 of 45 (26.7%)" are recomputed directly.
Tables: in "12 (26.7)" cells under a column headed "n = 45", a percentage is flagged only if *no* whole-number
        denominator up to the largest group named anywhere in the paper could give it, so missing data, row
        percentages and percentages of the whole study are not flagged.
Papers that print survey-weighted percentages are left out, because those never equal the raw counts.
"""
from __future__ import annotations

import math
import re

from detectors.common import Finding, decimals, normalise, plain, sentence_around

NAME, VERSION, TIER = "count_percent", "0.3.2", "T1"
MIN_GAP = 1.0      # percentage points, for explicit fractions in text
MIN_CELLS = 2      # impossible cells needed before a table is flagged
_FRACTION = re.compile(r"(?<![\w./-])(\d{1,6})\s*(?:/|\bof\b|\bout of\b)\s*(?:the\s+|a total of\s+)?(\d{1,6})\s*(?:[a-z]+\s+){0,2}[\(\[]\s*(\d{1,3}(?:\.\d+)?)\s*%\s*[\)\]]")
_CELL = re.compile(r"^\s*(\d{1,6})\s*[\(\[]\s*(\d{1,3}(?:\.\d+)?)\s*%?\s*[\)\]]\s*[a-z*†‡#]?\s*$")
_WEIGHTED = re.compile(r"\bweighted (?:percent|proportion|prevalence|estimate|frequenc|analys|sample|%)|\b(?:survey|sampling|sample|population) weights?\b|percentages? (?:are|were|was|is) weighted|weighted to (?:be|the|represent)", re.I)
_INT = r"(\d{1,3}(?:,\d{3})+|\d{1,7})"
_HEAD_N = re.compile(r"\b[nN]\s*=\s*" + _INT + r"\b")
_PERCENT = re.compile(r"%|percent", re.I)
_NOT_COUNTS = re.compile(r"mean|median|\bSD\b|\bSE\b|\bSEM\b|deviation|IQR|quartile|range|±|\bCI\b", re.I)
_GROUP = re.compile(r"\b" + _INT + r"\s+(?:[a-z-]+\s+){0,2}(?:patients|participants|subjects|cases|controls|samples|respondents|children|women|men|individuals|persons|people|students|isolates|articles|studies|records|households|animals|eyes|teeth)\b", re.I)


def _int(s: str) -> int:
    return int(s.replace(",", ""))


def fits(n: int, total: int, pct: str) -> bool:
    """True if n/total prints as pct under ordinary rounding or cutting off."""
    unit = 10.0 ** -decimals(pct)
    return abs(100.0 * n / total - float(pct)) <= unit * 1.001


def possible(n: int, max_total: int, pct: str) -> bool:
    v, unit = float(pct), 10.0 ** -decimals(pct)
    if n == 0 or v == 0:
        return n == 0 or 100.0 * n / max_total <= unit
    if v > 100 + unit:
        return False
    lo = max(n, math.floor(100.0 * n / (v + unit)) - 1)
    hi = min(max_total, math.ceil(100.0 * n / max(v - unit, 1e-9)) + 1)
    return any(fits(n, d, pct) for d in range(max(lo, 1), hi + 1))


def run(paper) -> tuple[list[Finding], int]:
    out, checked = [], 0
    if any(_WEIGHTED.search(plain(b) if b["t"] == "p" else f"{b.get('caption', '')} {b.get('foot', '')}") for b in paper.blocks if b.get("ref") is None):
        return [], 0
    largest = _largest_group(paper)
    for b in paper.blocks:
        if b["t"] == "p":
            text = plain(b)
            for m in _FRACTION.finditer(text):
                n, total, pct = int(m.group(1)), int(m.group(2)), m.group(3)
                if not 0 < total or n > total or float(pct) > 100:
                    continue
                checked += 1
                real = 100.0 * n / total
                if abs(real - float(pct)) > MIN_GAP and not fits(total - n, total, pct):
                    out.append(Finding(NAME, VERSION, TIER, "statistic", b["k"], "Count and percentage", sentence_around(text, m.start(), m.end()),
                                       f"The paper prints {pct}% for {n} of {total}, which is {real:.1f}%.",
                                       {"printed": m.group(0), "recomputed_percent": round(real, 2)}, score=round(abs(real - float(pct)), 2), threshold=MIN_GAP))
        elif b["t"] == "table" and b.get("rows"):
            found, n_checked = _table(b, largest)
            checked += n_checked
            out += found
    return out, checked


def _largest_group(paper) -> int:
    """Largest group size the paper mentions: any "n = X" or "X patients", in text, captions or tables."""
    best = 0
    for b in paper.blocks:
        if b.get("ref") is not None:
            continue
        text = plain(b) if b["t"] == "p" else normalise(" ".join([b.get("caption", ""), b.get("foot", "")] + [c for r in b.get("rows", []) for c in r]))
        best = max([best] + [_int(x) for x in _HEAD_N.findall(text) + _GROUP.findall(text)])
    return best


def _table(b, largest: int = 0) -> tuple[list[Finding], int]:
    rows = [[normalise(c) for c in r] for r in b["rows"]]
    heads: dict[int, int] = {}
    for r in rows[:4]:
        for i, c in enumerate(r):
            m = _HEAD_N.search(c)
            if m:
                heads[i] = _int(m.group(1))
    caption = normalise(b.get("caption", ""))
    width = max(len(r) for r in rows)
    if not heads or not _PERCENT.search(caption + " ".join(" ".join(r) for r in rows)):
        return [], 0
    cap_n = [_int(x) for x in _HEAD_N.findall(caption)]
    total = max([sum(heads.values()), largest] + cap_n)
    whole = bool(_PERCENT.search(caption))
    col_pct = {i for i in heads if any(i < len(r) and _PERCENT.search(r[i]) for r in rows[:4])}
    bad, checked = [], 0
    for r in rows:
        if len(r) != width:  # merged cells shift columns, so the header above a cell is uncertain
            continue
        for i, c in enumerate(r):
            m = _CELL.match(c)
            if not m or i not in heads or int(m.group(1)) > heads[i]:
                continue
            if _NOT_COUNTS.search(r[0]) or not ("%" in c or whole or i in col_pct or _PERCENT.search(r[0])):
                continue
            checked += 1
            n, pct = int(m.group(1)), m.group(2)
            if not possible(n, total, pct):
                bad.append({"row": r[0][:80], "cell": c, "column_n": heads[i], "percent_of_column": round(100.0 * n / heads[i], 2)})
    if len(bad) < MIN_CELLS or len(bad) > 0.5 * checked:  # mostly "impossible" means the cells are not count (percent)
        return [], checked
    first = bad[0]
    return [Finding(NAME, VERSION, TIER, "statistic", b["k"], b["label"], "; ".join(f"{x['row']}: {x['cell']}" for x in bad[:6]),
                    f"{len(bad)} of {checked} cells print a percentage that no whole-number total up to {total} can give, for example {first['cell']} in a column of {first['column_n']}.",
                    {"cells": bad[:12], "table_total": total}, score=len(bad), threshold=MIN_CELLS)], checked
