"""Find printed data columns that are a standard random-number sequence from R, Python, NumPy or MATLAB.

Simulated data usually starts from a seed such as 1, 42 or 123, and the same seed always gives the same numbers. The
check recreates the first 256 numbers for about 10,000 common seeds in each language, then looks for a table column that
equals one of those sequences after scaling and shifting (any mean and spread), to the last printed digit. The order must
match too. Papers that say they simulate data are left out. Needs numpy; runs locally.
"""
from __future__ import annotations

import math
import random
import re
from functools import lru_cache
from pathlib import Path
from statistics import NormalDist

from detectors.common import Finding, normalise

NAME, VERSION, TIER = "seeded_random", "0.1.1", "T1"
MIN_N, FIRST, LENGTH = 8, 12, 256
MAX_ACROSS = 4  # columns filled row by row that are still followed
MAX_CHANCE = 1e-6  # expected number of chance matches per column, over every seed, start and language tried
SEEDS = [*range(10000), 10000, 12345, 54321, 99999, 31415, 27182, 100000, 123456, 314159, 271828, 654321, 1234567, 12345678, 123456789, 987654321, 2147483647]
STORE = Path.home() / "risdata" / "prng"
DECLARED = re.compile(r"simulat|synthetic data|monte[ -]carlo|random(?:ly)?[ -](?:generated|number)|generated data|bootstrap", re.I)
_NUM = re.compile(r"^-?\d+(?:\.\d+)?$")
_M = 0xFFFFFFFF


# ---------------------------------------------------------------- the sequences

def _twister(state: list[int]) -> random.Random:
    r = random.Random()
    r.setstate((3, (*state, 624), None))
    return r


def _numpy_state(seed: int) -> list[int]:
    s = [seed & _M]
    for i in range(1, 624):
        s.append((1812433253 * (s[-1] ^ (s[-1] >> 30)) + i) & _M)
    return s


def _r_state(seed: int) -> list[int]:
    for _ in range(50):
        seed = (69069 * seed + 1) & _M
    out = []
    for _ in range(625):
        seed = (69069 * seed + 1) & _M
        out.append(seed)
    return out[1:]


def r_uniform(seed: int, n: int) -> list[float]:
    g = _twister(_r_state(seed))
    return [g.getrandbits(32) * 2.3283064365386963e-10 for _ in range(n)]


def r_normal(seed: int, n: int) -> list[float]:
    u, q = r_uniform(seed, 2 * n), NormalDist().inv_cdf
    return [q((int(134217728 * u[2 * i]) + u[2 * i + 1]) / 134217728) for i in range(n)]


def python_uniform(seed: int, n: int) -> list[float]:
    g = random.Random(seed)
    return [g.random() for _ in range(n)]


def python_normal(seed: int, n: int) -> list[float]:
    g = random.Random(seed)
    return [g.gauss(0, 1) for _ in range(n)]


def matlab_uniform(seed: int, n: int) -> list[float]:
    """rand after rng(seed); the same numbers as numpy.random.seed(seed) and rand, except that MATLAB turns 0 into 5489."""
    g = _twister(_numpy_state(seed))
    return [g.random() for _ in range(n)]


def _np():
    import numpy
    return numpy


SOURCES = {
    "R rnorm": ("normal", r_normal), "R runif": ("uniform", r_uniform),
    "Python random.gauss": ("normal", python_normal), "Python random.random": ("uniform", python_uniform),
    "NumPy randn": ("normal", lambda s, n: _np().random.RandomState(s % 2**32).randn(n)), "NumPy or MATLAB rand": ("uniform", matlab_uniform),
    "NumPy default_rng normal": ("normal", lambda s, n: _np().random.default_rng(s).standard_normal(n)),
    "NumPy default_rng random": ("uniform", lambda s, n: _np().random.default_rng(s).random(n)),
}


@lru_cache(maxsize=1)
def tables() -> dict:
    """One array (seeds x LENGTH) per source, built once and then shared between processes from disk."""
    np, out = _np(), {}
    STORE.mkdir(parents=True, exist_ok=True)
    for name, (_, make) in SOURCES.items():
        path = STORE / f"{re.sub(r'[^A-Za-z]+', '_', name)}_{len(SEEDS)}_{LENGTH}.npy"
        if not path.is_file():
            tmp = path.with_suffix(f".{random.getrandbits(32)}.npy")
            np.save(tmp, np.array([make(s, LENGTH) for s in SEEDS], dtype=np.float32))
            tmp.replace(path)
        out[name] = np.load(path, mmap_mode="r")
    return out


# ---------------------------------------------------------------- matching

def columns(rows: list[list[str]]) -> list[tuple[int, list[str], int]]:
    """(column, printed values, number of numeric columns) for columns that look like individual measurements."""
    width = max((len(r) for r in rows), default=0)
    full = [r for r in rows if len(r) == width]
    numeric = []
    for j in range(width):
        v = [c for r in full if _NUM.match(c := normalise(r[j]))]
        if len(v) < MIN_N or len(v) < 0.6 * len(full):
            continue
        digits = sorted(len(c.lstrip("-").replace(".", "").lstrip("0")) for c in v)
        if digits[len(v) // 2] >= 2 and len(set(v)) >= 0.7 * len(v):
            numeric.append((j, v))
    return [(j, v, len(numeric)) for j, v in numeric]


@lru_cache(maxsize=None)
def index(name: str, step: int):
    """For every three numbers `step` apart in a sequence, (b - a) / (c - a), sorted, with where each came from.

    That ratio stays the same however a sequence is scaled or shifted, so a printed column can be looked up directly."""
    np = _np()
    base = STORE / f"{re.sub(r'[^A-Za-z]+', '_', name)}_{len(SEEDS)}_{LENGTH}_by{step}"
    paths = [base.with_name(f"{base.name}_{x}.npy") for x in ("ratio", "place")]
    if not all(p.is_file() for p in paths):
        z = np.asarray(tables()[name], dtype=np.float64)
        a, b, c = z[:, :LENGTH - 2 * step], z[:, step:LENGTH - step], z[:, 2 * step:]
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.nan_to_num((b - a) / (c - a), nan=1e30, posinf=1e30, neginf=-1e30).ravel()
        order = np.argsort(r)
        place = (order // a.shape[1]) * LENGTH + order % a.shape[1]
        for path, data in zip(paths, (r[order].astype(np.float32), place.astype(np.int32))):
            tmp = path.with_suffix(f".{random.getrandbits(32)}.npy")
            np.save(tmp, data)
            tmp.replace(path)
    return [np.load(p, mmap_mode="r") for p in paths]


def match(values: list[str], across: int = 1) -> dict | None:
    """The sequence that these printed values follow, or None. `across` is the number of columns filled row by row."""
    np = _np()
    x = np.array([float(v) for v in values])
    half = 0.5 * 10.0 ** -max(len(v.partition(".")[2]) for v in values) * 1.02
    best = None
    for at in [0] + ([len(x) // 2] if len(x) >= 2 * MIN_N else []):
        part = x[at:at + FIRST]
        m = len(part)
        for log in (False, True):
            if log and part.min() <= 0:
                continue
            y = np.log(part) if log else part
            h = half / part.min() if log else half
            span = y.max() - y.min()
            if span <= 20 * h:
                continue
            gap = y[2:] - y[:-2]
            with np.errstate(divide="ignore", invalid="ignore"):
                ratio = (y[1:-1] - y[:-2]) / gap
                slack = np.where(np.abs(gap) > 4 * h, 2 * h * (1 + np.abs(ratio)) / (np.abs(gap) - 2 * h), np.inf)
                i = int(np.argmin(slack / (1 + ratio ** 2)))  # the three neighbours that narrow the search most
            if not np.isfinite(slack[i]):
                continue
            near = slack[i] * 1.01 + 1e-5 * (1 + abs(ratio[i]))
            for step in {1, min(across, MAX_ACROSS)}:
                width = LENGTH - (m - 1) * step
                chance = len(SEEDS) * width * len(SOURCES) * 4 * (6 * h / span) ** (m - 2)
                if chance >= MAX_CHANCE:  # with so few digits even a perfect match would prove nothing
                    continue
                for name, (shape, _) in SOURCES.items():
                    if log and shape != "normal":
                        continue
                    ratios, places = index(name, step)
                    lo, hi = np.searchsorted(ratios, np.array([ratio[i] - near, ratio[i] + near], dtype=np.float32))
                    where = np.asarray(places[lo:hi])
                    s, o = where // LENGTH, where % LENGTH - i * step
                    ok = (o >= 0) & (o < width)
                    s, o = s[ok], o[ok]
                    if not len(s):
                        continue
                    w = tables()[name][s[:, None], o[:, None] + np.arange(m) * step].astype(np.float64)
                    wc = w - w.mean(1, keepdims=True)
                    b = (wc * (y - y.mean())).sum(1) / (wc ** 2).sum(1)
                    fit = y.mean() + b[:, None] * wc
                    off = np.abs((np.exp(np.clip(fit, -700, 700)) if log else fit) - part).max(1)
                    k = int(off.argmin())
                    if off[k] <= half * 1.6 and (best is None or chance < best["chance"]):  # least squares moves the line a little
                        best = {"source": name, "seed": SEEDS[int(s[k])], "start": int(o[k]) + 1, "step": step, "log": log, "matched": m, "from_row": at + 1, "chance": chance}
    return best and _whole(x, half, best)


def _whole(x, half: float, hit: dict) -> dict:
    """Widen a match to the whole column when every value follows the same stretch of the sequence."""
    np = _np()
    first = hit["start"] - 1 - (hit["from_row"] - 1) * hit["step"]
    last = first + (len(x) - 1) * hit["step"]
    if first < 0 or last >= LENGTH or hit["log"] and x.min() <= 0:
        return hit
    w = tables()[hit["source"]][SEEDS.index(hit["seed"]), first:last + 1:hit["step"]].astype(np.float64)
    b, a = np.polyfit(w, np.log(x) if hit["log"] else x, 1)
    fit = np.exp(a + b * w) if hit["log"] else a + b * w
    return {**hit, "start": first + 1, "from_row": 1, "matched": len(x)} if np.abs(fit - x).max() <= half * 1.6 else hit


def run(paper) -> tuple[list[Finding], int]:
    tabs = [(b, columns(b["rows"])) for b in paper.blocks if b["t"] == "table"]
    tabs = [(b, c) for b, c in tabs if c]
    if not tabs:
        return [], 0
    text = " ".join([b.get("html", "") for b in paper.blocks if b["t"] == "p" and b.get("ref") is None] + [b["caption"] for b, _ in tabs])
    if DECLARED.search(text):
        return [], 0
    out, n = [], 0
    for b, cols in tabs:
        for j, values, across in cols[:12]:
            n += 1
            hit = match(values, across)
            if hit:
                head = normalise(b["rows"][0][j]) if j < len(b["rows"][0]) else ""
                shown = values[hit["from_row"] - 1:hit["from_row"] - 1 + hit["matched"]]
                out.append(Finding(NAME, VERSION, TIER, "statistic", b["k"], b["label"], "; ".join(shown[:20]),
                                   f"{'All ' if hit['matched'] == len(values) else ''}{hit['matched']} values in a row in column {head[:40] or j + 1} equal the {hit['source']} sequence for seed {hit['seed']}, scaled and shifted. The paper does not mention simulated data.",
                                   hit, score=-math.log10(max(hit["chance"], 1e-300)), threshold=-math.log10(MAX_CHANCE)))
    return out, n
