"""Shared helpers: plain text of a paper's blocks, rounding intervals, and exact p-values (standard library only)."""
from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Finding:
    detector: str
    version: str
    tier: str            # T1 strong, T2 medium
    kind: str            # finding_type in the tracker
    block: str           # block key in the parsed paper
    label: str           # where, in words
    quote: str           # exact words or cells from the paper
    claim: str           # one neutral sentence: what does not add up
    evidence: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0
    threshold: float = 0.0


def plain(block: dict[str, Any]) -> str:
    """Text of a paragraph block; superscripts are marked so 10<sup>-3</sup> is not read as 10-3."""
    t = re.sub(r"<sup>\s*([−–-]?\d+)\s*</sup>", r"^\1", block.get("html", ""))
    return normalise(html.unescape(re.sub(r"<[^>]+>", "", t)))


def normalise(t: str) -> str:
    t = t.replace("−", "-").replace("‐", "-").replace("‑", "-").replace(" ", " ").replace(" ", " ").replace(" ", " ")
    t = t.replace("·", ".").replace("⩽", "≤").replace("⩾", "≥").replace("＜", "<").replace("＝", "=")
    return re.sub(r"\s+", " ", t).strip()


def decimals(s: str) -> int:
    return len(s.split(".")[1]) if "." in s else 0


def span(s: str) -> tuple[float, float]:
    """Every value that could have been rounded (or cut off) to the printed number."""
    v, unit = float(s), 10.0 ** -decimals(s)
    return (v - unit / 2, v + unit) if v >= 0 else (v - unit, v + unit / 2)


def sentence_around(text: str, a: int, b: int, width: int = 320) -> str:
    left = max(text.rfind(". ", 0, a) + 2 if text.rfind(". ", 0, a) >= 0 else 0, a - width)
    m = re.compile(r"[.;](?=\s+[A-Z]|$)").search(text, b)
    right = min(m.end() if m else len(text), b + width)
    return text[left:right].strip()


# ---------------------------------------------------------------- distributions

def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 1000):
        for num in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)), -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 + num * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + num / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1.0) < 1e-13:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    return front * _betacf(a, b, x) / a if x < (a + 1) / (a + b + 2) else 1.0 - front * _betacf(b, a, 1 - x) / b


def gammaincc(a: float, x: float) -> float:
    """Upper regularised incomplete gamma."""
    if x <= 0:
        return 1.0
    front = math.exp(-x + a * math.log(x) - math.lgamma(a))
    if x < a + 1:
        term = total = 1.0 / a
        n = a
        for _ in range(5000):
            n += 1
            term *= x / n
            total += term
            if term < total * 1e-15:
                break
        return max(0.0, 1.0 - total * front)
    b, c = x + 1 - a, 1e300
    d = 1.0 / b
    h = d
    for i in range(1, 5000):
        an = -i * (i - a)
        b += 2
        d = 1.0 / (an * d + b or 1e-300)
        c = b + an / c or 1e-300
        h *= d * c
        if abs(d * c - 1.0) < 1e-14:
            break
    return front * h


def p_t(t: float, df: float) -> float:
    return betainc(df / 2, 0.5, df / (df + t * t))


def p_f(f: float, d1: float, d2: float) -> float:
    return betainc(d2 / 2, d1 / 2, d2 / (d2 + d1 * f)) if f > 0 else 1.0


def p_chi2(x: float, df: float) -> float:
    return gammaincc(df / 2, x / 2)


def p_z(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))
