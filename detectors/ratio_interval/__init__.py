"""Check odds, risk and hazard ratios against the confidence interval and p-value printed with them."""
from __future__ import annotations

import math
import re

from detectors.common import Finding, p_z, plain, sentence_around, span

NAME, VERSION, TIER = "ratio_interval", "0.1.1", "T1"
MARGIN = 2.0  # the p implied by the interval must be past 0.05 by this factor
_V = r"(\d{1,4}(?:\.\d+)?)"
_RX = re.compile(
    r"\b(?:a|adj(?:usted)?\s+|c|crude\s+)?(OR|RR|HR|odds ratio|risk ratio|relative risk|hazards? ratio)s?\s*(?:\((?:OR|RR|HR|aOR|aHR)\))?\s*(?:=|:|of|was|,)?\s*" + _V
    + r"\s*[,;]?\s*[\(\[]?\s*(?:95\s*%\s*)(?:CI|confidence intervals?)\s*(?:\(CI\))?\s*[=:,]?\s*[\(\[]?\s*" + _V + r"\s*(?:-|–|—|to|,|;)\s*" + _V
    + r"\s*[\)\]]?(?:\s*[,;:]?\s*\(?\s*[pP]\s*(?:-?\s*values?)?\s*([<>=≤≥])\s*(0?\.\d+))?", re.I)


def implied_p(est: str, lo: str, hi: str) -> tuple[float, float]:
    """Smallest and largest two-sided p the printed interval allows, given rounding."""
    ps = []
    for l in span(lo):
        for h in span(hi):
            for e in span(est):
                if l > 0 and h > l and e > 0:
                    ps.append(p_z(math.log(e) / ((math.log(h) - math.log(l)) / 3.92)))
    return (min(ps), max(ps)) if ps else (0.0, 1.0)


def run(paper) -> tuple[list[Finding], int]:
    out, checked = [], 0
    for b in paper.blocks:
        if b["t"] != "p":
            continue
        text = plain(b)
        for m in _RX.finditer(text):
            _, est, lo, hi, op, p = m.groups()
            if float(lo) <= 0 or float(hi) <= float(lo):
                continue
            if any(float(lo) / k <= float(est) <= float(hi) / k for k in (10, 100, 1000)):
                continue  # the interval is printed as percentages, or its decimal point was lost
            checked += 1
            e, l, h = span(est), span(lo), span(hi)
            claim, score = "", 0.0
            if e[1] < l[0] or e[0] > h[1]:
                claim, score = f"The ratio {est} lies outside its own 95% interval, {lo} to {hi}.", 1.0
            elif op:
                pmin, pmax = implied_p(est, lo, hi)
                sig = op in "<≤" and float(p) <= 0.05 or op == "=" and float(p) < 0.05
                not_sig = op in ">≥" and float(p) >= 0.05 or op == "=" and float(p) > 0.05
                if sig and pmin > 0.05 * MARGIN and l[1] < 1 < h[0]:
                    claim, score = f"The interval {lo} to {hi} includes 1, yet the paper prints p {op} {p}. The interval implies p of about {pmin:.2g} or more.", pmin
                elif not_sig and pmax < 0.05 / MARGIN and (l[0] > 1 or h[1] < 1):
                    claim, score = f"The interval {lo} to {hi} excludes 1, yet the paper prints p {op} {p}. The interval implies p of about {pmax:.2g} or less.", pmax
            if claim:
                out.append(Finding(NAME, VERSION, TIER, "statistic", b["k"], "Ratio and interval", sentence_around(text, m.start(), m.end()), claim,
                                   {"printed": m.group(0)}, score=round(score, 4), threshold=0.05))
    return out, checked
