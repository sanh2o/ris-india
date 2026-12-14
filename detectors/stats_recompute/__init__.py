"""Recompute p-values from the test statistic and degrees of freedom printed beside them.

Flags only results where the printed and recomputed p fall on opposite sides of 0.05 by a clear margin,
after allowing for rounding and for a one-tailed test.
"""
from __future__ import annotations

import re

from detectors.common import Finding, p_chi2, p_f, p_t, p_z, plain, sentence_around, span

NAME, VERSION, TIER = "stats_recompute", "0.1.0", "T1"
MARGIN = 1.25  # recomputed p must be past 0.05 by this factor
_N = r"(\d+(?:\.\d+)?)"
_P = r"\s*[,;:]?\s*(?:and\s+|with\s+)?\(?\s*[pP]\s*(?:-?\s*values?)?\s*([<>=≤≥])\s*(0?\.\d+|1\.0+)(?!\d|\s*[×x*]\s*10)"
_S = r"\s*=\s*(-?\d*\.?\d+)"
PATTERNS = [
    ("t", re.compile(r"\bt\s*[\(\[]\s*" + _N + r"\s*[\)\]]" + _S + _P)),
    ("F", re.compile(r"\bF\s*[\(\[]\s*" + _N + r"\s*[,;]\s*" + _N + r"\s*[\)\]]" + _S + _P)),
    ("chi2", re.compile(r"(?:χ|\bX|\bchi)\s*-?\s*(?:\^?2|²|squared?)?\s*[\(\[]\s*(?:df\s*=\s*)?" + _N + r"\s*(?:[,;]\s*[Nn]\s*=\s*\d+\s*)?[\)\]]" + _S + _P)),
    ("r", re.compile(r"\br\s*[\(\[]\s*" + _N + r"\s*[\)\]]" + _S + _P)),
    ("z", re.compile(r"\b[zZ]" + _S + _P)),
]


def p_range(kind: str, dfs: list[float], stat: str) -> tuple[float, float]:
    lo, hi = span(stat)
    near = 0.0 if lo <= 0 <= hi else min(abs(lo), abs(hi))
    far = max(abs(lo), abs(hi))

    def p(v: float) -> float:
        if kind == "t":
            return p_t(v, dfs[0])
        if kind == "F":
            return p_f(v, dfs[0], dfs[1])
        if kind == "chi2":
            return p_chi2(v, dfs[0])
        if kind == "r":
            v = min(v, 0.999999)
            return p_t(v * (dfs[0] / (1 - v * v)) ** 0.5, dfs[0])
        return p_z(v)

    return p(far), p(near)


def contradicts(kind: str, dfs: list[float], stat: str, op: str, p: str) -> tuple[bool, float, float]:
    """(flag, lowest p, highest p). True when the printed p cannot sit on the same side of 0.05."""
    lo, hi = p_range(kind, dfs, stat)
    val = float(p)
    says_sig = (op in "<≤" and val <= 0.05) or (op == "=" and val < 0.05)
    says_not = (op in ">≥" and val >= 0.05) or (op == "=" and val > 0.05)
    one_tailed_lo, one_tailed_hi = (lo / 2, hi / 2) if kind in "trz" else (lo, hi)
    if says_sig:
        return one_tailed_lo > 0.05 * MARGIN, lo, hi
    if says_not:
        return hi < 0.05 / MARGIN and (2 * hi < 0.05 / MARGIN or kind not in "trz"), lo, hi
    return False, lo, hi


def results(text: str):
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            g = list(m.groups())
            p, op, stat = g.pop(), g.pop(), g.pop()
            dfs = [float(x) for x in g]
            if any(d <= 0 for d in dfs) or (kind == "r" and abs(float(stat)) > 1) or (kind == "F" and float(stat) < 0):
                continue
            yield m, kind, dfs, stat, op, p


def run(paper) -> tuple[list[Finding], int]:
    out, checked = [], 0
    for b in paper.blocks:
        if b["t"] != "p":
            continue
        text = plain(b)
        for m, kind, dfs, stat, op, p in results(text):
            checked += 1
            bad, lo, hi = contradicts(kind, dfs, stat, op, p)
            if bad:
                shown = f"{lo:.3g}" if f"{lo:.2g}" == f"{hi:.2g}" else f"{lo:.3g} to {hi:.3g}"
                out.append(Finding(NAME, VERSION, TIER, "statistic", b["k"], "Test result", sentence_around(text, m.start(), m.end()),
                                   f"The paper prints p {op} {p}, but the printed test result gives p = {shown}.",
                                   {"printed": m.group(0), "recomputed_p": shown, "test": kind}, score=round(max(lo, 1e-12), 6), threshold=0.05))
    return out, checked
