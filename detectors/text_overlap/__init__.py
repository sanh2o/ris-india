"""Find long passages shared word for word with an earlier paper in the corpus.

Each paper leaves a set of sampled 9-word fingerprints in the corpus database. Papers sharing enough of them are
compared in full, and only runs of at least 60 identical consecutive words outside the methods, references and
statements count. 300 such words are needed for a flag.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from typing import Any, Callable

from detectors.common import Finding, plain

NAME, VERSION, TIER = "text_overlap", "0.2.0", "T1"
SHINGLE, KEEP_ONE_IN, MIN_SHARED = 9, 12, 12
MIN_RUN, MIN_WORDS = 60, 300
COMMON = 8  # a fingerprint seen in this many papers is boilerplate
SCHEMA = "CREATE TABLE IF NOT EXISTS fingerprints (h INTEGER, pmcid TEXT, PRIMARY KEY (h, pmcid)) WITHOUT ROWID"


def words(paper) -> list[tuple[str, str]]:
    """(word, block) for every paragraph that should be original writing."""
    out = []
    for b in paper.blocks:
        if b["t"] == "p" and b.get("ref") is None and b.get("section_type") not in ("Methods", "References", "Supplement"):
            out += [(w, b["k"]) for w in re.findall(r"[a-z0-9]+", plain(b).lower())]
    return out


def prints(ws: list[tuple[str, str]]) -> set[int]:
    toks = [w for w, _ in ws]
    out = set()
    for i in range(len(toks) - SHINGLE + 1):
        h = int.from_bytes(hashlib.blake2b(" ".join(toks[i:i + SHINGLE]).encode(), digest_size=7).digest(), "big")
        if h % KEEP_ONE_IN == 0:
            out.add(h)
    return out


def shared_runs(a: list[tuple[str, str]], b: list[tuple[str, str]]) -> list[tuple[int, int]]:
    """Maximal identical runs of at least MIN_RUN words, as (start in a, length)."""
    tb = [w for w, _ in b]
    ta = [w for w, _ in a]
    index: dict[tuple[str, ...], list[int]] = {}
    for j in range(len(tb) - SHINGLE + 1):
        index.setdefault(tuple(tb[j:j + SHINGLE]), []).append(j)
    runs, i = [], 0
    while i <= len(ta) - SHINGLE:
        best = 0
        for j in index.get(tuple(ta[i:i + SHINGLE]), [])[:20]:
            n = SHINGLE
            while i + n < len(ta) and j + n < len(tb) and ta[i + n] == tb[j + n]:
                n += 1
            best = max(best, n)
        if best >= MIN_RUN:
            runs.append((i, best))
        i += max(best - SHINGLE + 2, 1) if best else 1
    return runs


def _same_work(a, b) -> bool:
    """A preprint and its published version, or two copies of one paper."""
    x, y = (set(re.findall(r"[a-z0-9]{3,}", (getattr(p, "title", "") or "").lower())) for p in (a, b))
    return bool(x and y) and len(x & y) >= 0.8 * min(len(x), len(y)) and min(len(x), len(y)) >= 4


def run(paper, conn: sqlite3.Connection, load: Callable[[str], Any]) -> tuple[list[Finding], int]:
    conn.execute(SCHEMA)
    ws = words(paper)
    fp = prints(ws)
    shared: dict[str, int] = {}
    for h in fp:
        others = [r[0] for r in conn.execute("SELECT pmcid FROM fingerprints WHERE h = ? LIMIT ?", (h, COMMON + 1)) if r[0] != paper.pmcid]
        if len(others) <= COMMON:
            for o in others:
                shared[o] = shared.get(o, 0) + 1
    conn.executemany("INSERT OR IGNORE INTO fingerprints VALUES (?, ?)", [(h, paper.pmcid) for h in fp])
    out = []
    for other_id, n in sorted(shared.items(), key=lambda kv: -kv[1])[:3]:
        if n < MIN_SHARED:
            break
        other = load(other_id)
        if other is None or not paper.published or not other.published or (other.doi and other.doi == paper.doi):
            continue
        if _same_work(paper, other):
            continue
        runs = shared_runs(ws, words(other))
        total = sum(r[1] for r in runs)
        preprint = "arXiv" in paper.pmcid or "arXiv" in other.pmcid
        if total < MIN_WORDS or preprint and total > 0.3 * min(len(ws), len(words(other))):  # a preprint and its later version
            continue
        start, length = max(runs, key=lambda r: r[1])
        later = paper.published >= other.published
        out.append(Finding(NAME, VERSION, TIER, "text", ws[start][1], "Shared text", " ".join(w for w, _ in ws[start:start + min(length, 60)]),
                           f"{total} words in runs of {MIN_RUN} or more are identical to {'an earlier' if later else 'a later'} paper, {other.pmcid}.",
                           {"other_paper": other.pmcid, "other_doi": other.doi, "other_published": other.published.isoformat(), "shared_words": total,
                            "longest_run": length, "share_of_paper": round(total / max(len(ws), 1), 3)}, score=total, threshold=MIN_WORDS))
    return out, len(ws)
