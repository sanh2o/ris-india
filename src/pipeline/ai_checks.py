#!/usr/bin/env python3
"""OpenRouter steps of the screen. Local detectors always run first; these do what fixed rules cannot.

number_mismatch   reads the abstract against the results and tables for the same quantity given two different values.
second_look       reads each flag beside its context and looks for an ordinary explanation.

A second reader (src/pipeline/second_reader.py: Claude Haiku through the local `claude` command line, on the owner's Claude
plan) answers the number_mismatch prompt for papers the OpenRouter budget has not reached. Its answers are used only for
exactly the same prompt, through the same acceptance rules, and each finding records which model read the paper.

The model never decides alone: an answer is kept only if its quotes are verbatim in the paper and the numbers check
out locally. A second look can lower a flag's standing but cannot dismiss it; only a person can.
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any, Optional

import requests

from detectors.common import Finding, normalise, plain
from pipeline.llm_client import MAIN_DIR, LLMBudgetOrPolicyError, build_request_body, call_openrouter, request_digest
from pipeline.paper_text import CONDUCT, Paper

NAME, VERSION, TIER = "number_mismatch", "0.2.1", "T2"
_NUM = re.compile(r"(?<![\d.])\d+(?:,\d{3})*(?:\.\d+)?")
READER_DIR = MAIN_DIR / "data" / "interim" / "reader_answers"  # one JSON per paper from the second reader


def prompt_digest(system: str, user: str) -> str:
    """The digest of the request DeepSeek would get for this prompt: ties a second-reader answer to the exact text."""
    return request_digest(build_request_body(messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=3000, reasoning=False))


def reader_ids() -> set[str]:
    return {f.stem for f in READER_DIR.glob("*.json")} if READER_DIR.is_dir() else set()


def reader_answer(pid: str, system: str, user: str) -> Optional[dict[str, Any]]:
    """The second reader's answer for this paper, if it read exactly this prompt."""
    try:
        d = json.loads((READER_DIR / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return None
    ok = isinstance(d, dict) and d.get("digest") == prompt_digest(system, user) and isinstance(d.get("answer"), dict)
    return d if ok else None


class Budget:
    """Spending limit for one run, on top of the client's monthly cap."""

    def __init__(self, usd: float) -> None:
        self.limit, self.usd, self.calls, self.errors, self.cut_off, self.last_error = usd, 0.0, 0, 0, 0, ""
        self._lock = threading.Lock()  # calls run side by side

    @property
    def left(self) -> bool:
        return self.usd < self.limit and self.errors < 20

    def ask(self, system: str, user: str, task: str, reasoning: Optional[bool] = None) -> Optional[dict[str, Any]]:
        live = self.left  # with no money left, answers already paid for are still used
        try:
            r = call_openrouter([{"role": "system", "content": system}, {"role": "user", "content": user}], task=task, session="screen", max_tokens=3000, live=live, reasoning=reasoning)
        except (LLMBudgetOrPolicyError, requests.RequestException, KeyError, ValueError) as exc:
            if not live:
                return None
            with self._lock:
                self.errors += 1
                self.last_error = str(exc)[:200]
            return None
        if not r["cache_hit"]:
            with self._lock:
                self.calls += 1
                self.usd += float((r.get("usage") or {}).get("cost") or 0)
        if r.get("finish_reason") == "length":
            with self._lock:
                self.cut_off += 1
        try:
            out = json.loads(r.get("content") or "")
        except ValueError:
            return self.ask(system, user, task, False) if reasoning is None else None  # cut off while reasoning: ask once more without it
        return out if isinstance(out, dict) else None


def _flat(s: str) -> str:
    return re.sub(r"[^\w.%<>=]+", " ", normalise(s)).lower().strip()


def _block_text(b: dict[str, Any]) -> str:
    if b["t"] == "p":
        return plain(b)
    if b["t"] == "table":
        return normalise(f"{b['label']}: {b['caption']} | " + " | ".join(" ; ".join(r) for r in b["rows"][:30]) + f" | {b.get('foot', '')}")
    return ""


# ---------------------------------------------------------------- abstract against results

MISMATCH = (
    "You compare a research paper's abstract with its results and tables. Find places where the abstract gives a number for a quantity and the "
    "results or a table give a clearly different number for exactly the same quantity: same group, same time point, same unit, same statistic. "
    "Ignore rounding, different subgroups, different time points, change versus final value, percentages versus counts, and anything uncertain. Most papers have none. "
    'Return JSON only: {"mismatches": [{"quantity": "what is measured, in a few words", "abstract_quote": "6 to 30 words copied exactly from the abstract", "abstract_number": "12.4", '
    '"body_id": "b31", "body_quote": "words or table cells copied exactly from that block", "body_number": "14.2"}]}. At most 3. If there are none: {"mismatches": []}.'
)


def mismatch_input(paper: Paper) -> Optional[tuple[str, dict[str, str], str]]:
    abstract = " ".join(plain(b) for b in paper.blocks if b["t"] == "p" and b.get("section_type") == "Abstract")
    body = {b["k"]: _block_text(b) for b in paper.blocks
            if b.get("ref") is None and (b["t"] == "table" or b["t"] == "p" and b.get("section_type") in ("Results", "Other", "Conclusion")) and _NUM.search(_block_text(b))}
    if len(_NUM.findall(abstract)) < 3 or not body:
        return None
    wanted = set(_NUM.findall(abstract))
    ranked = sorted(body, key=lambda k: (-len(wanted & set(_NUM.findall(body[k]))), int(k[1:])))
    keep, size = set(), 0
    for k in ranked:
        n = len(body[k][:2600])
        if size + n <= 13000:
            keep.add(k)
            size += n
    text = "\n".join(f"[{k}] {t[:2600]}" for k, t in body.items() if k in keep)
    return abstract[:3500], body, text


def _body_numbers(paper: Paper) -> set[str]:
    return set(_NUM.findall(" ".join(_block_text(b) for b in paper.blocks if b.get("ref") is None and b.get("section_type") != "Abstract")))


def unmatched_numbers(paper: Paper, abstract: str) -> set[str]:
    """Numbers in the abstract that appear nowhere else in the paper. Only these can become a mismatch finding."""
    return set(_NUM.findall(abstract)) - _body_numbers(paper)


def accept_mismatch(raw: dict[str, Any], abstract: str, body: dict[str, str], paper: Paper) -> list[Finding]:
    blocks = {b["k"]: b for b in paper.blocks}
    body_nums, abs_nums = _body_numbers(paper), set(_NUM.findall(abstract))
    out = []
    items = raw.get("mismatches")
    for m in items if isinstance(items, list) else []:
        if not isinstance(m, dict):
            continue
        key = str(m.get("body_id", "")).strip("[] ")
        aq, bq = normalise(str(m.get("abstract_quote", ""))), normalise(str(m.get("body_quote", "")))
        an, bn = (_NUM.search(normalise(str(m.get(k, "")))) for k in ("abstract_number", "body_number"))
        if key not in body or not an or not bn or len(aq.split()) < 4 or _flat(aq) not in _flat(abstract) or _flat(bq) not in _flat(body[key]) or CONDUCT.search(str(m.get("quantity"))):
            continue
        a, b = an.group(0), bn.group(0)
        x, y = float(a.replace(",", "")), float(b.replace(",", ""))
        # The abstract's number turning up elsewhere in the body, or the reverse, means two different quantities.
        if a not in _NUM.findall(aq) or b not in _NUM.findall(bq) or a in body_nums or b in abs_nums:
            continue
        unit = max(10.0 ** -len(v.partition(".")[2]) if "." in v else 1.0 for v in (a, b))
        if abs(x - y) <= unit * 1.01 or x and y and any(abs(x / y / 10 ** k - 1) < 0.006 for k in (-9, -6, -3, -2, -1, 1, 2, 3, 6, 9)):
            continue  # rounding, or the same value in another unit
        what = normalise(str(m.get("quantity", "")))[:90] or "the same quantity"
        out.append(Finding(NAME, VERSION, TIER, "statistic", key, blocks[key].get("label") or "Results text", bq,
                           f"The abstract gives {a} for {what}; the body gives {b}.", {"abstract_quote": aq, "abstract_number": a, "body_number": b}, score=1, threshold=1))
    return out


def number_mismatch(paper: Paper, budget: Budget, reasoning: Optional[bool] = False) -> Optional[list[Finding]]:
    """None means the check did not run."""
    got = mismatch_input(paper)
    if not got:
        return []
    abstract, body, text = got
    if not unmatched_numbers(paper, abstract):
        # Every number in the abstract also appears in the body, and accept_mismatch() rejects any mismatch whose abstract
        # number does: the answer could never be used, so the paper counts as checked without asking. Measured on 2,612
        # papers read so far: 73% of the calls skipped, none of the 137 flagged papers lost.
        return []
    user = f"ABSTRACT\n{abstract}\n\nRESULTS AND TABLES\n{text}"
    second = reader_answer(paper.pmcid, MISMATCH, user)
    if second:
        found = accept_mismatch(second["answer"], abstract, body, paper)
        for f in found:
            f.evidence["reader"] = second["model"]
        return found
    raw = budget.ask(MISMATCH, user, "number_mismatch", reasoning)
    return None if raw is None else accept_mismatch(raw, abstract, body, paper)


# ---------------------------------------------------------------- second look at every flag

SECOND = (
    "You are the second reader in a careful, cautious check of research papers. Software flagged places where something printed in a paper does not add up. "
    "For each flag, read the context and choose one verdict. "
    '"misread": the software misread the text, for example the numbers belong to different things or a symbol was mistaken. '
    '"explained": the paper itself gives an ordinary reason, for example a one-tailed test, a corrected p-value, a subgroup or different total, missing data, or the authors say the cited work was retracted. '
    '"holds": neither applies and the printed items really are inconsistent as described. "unclear": the context is not enough. '
    'For misread and explained, quote 3 to 40 words copied exactly from the context that show it. Never comment on people, motives or honesty. '
    'Return JSON only: {"checks": [{"flag": 1, "verdict": "holds", "quote": "", "reason": "one plain sentence, at most 25 words"}]}'
)
_HINTS = re.compile(r"one-?\s?(?:tailed|sided)|bonferroni|adjusted|corrected|greenhouse|missing|denominator|excluded|percentages? (?:were|was|are|is)|multiple response|weighted|retract", re.I)
VERDICTS = ("holds", "explained", "misread", "unclear")


def flag_context(paper: Paper, f: Finding) -> str:
    blocks = {b["k"]: b for b in paper.blocks}
    parts = [_block_text(blocks[f.block])[:3500]]
    if f.detector == "retracted_reference":
        n = re.match(r"\s*(\d+)\.", f.quote)
        if n:
            rx = re.compile(rf"[\[(,;–-]\s*{n.group(1)}\s*[\]),;–-]|\^{n.group(1)}\b")
            parts += [plain(b)[:900] for b in paper.blocks if b["t"] == "p" and b.get("ref") is None and rx.search(plain(b))][:3]
    if f.detector == NAME:
        parts.append("ABSTRACT: " + " ".join(plain(b) for b in paper.blocks if b["t"] == "p" and b.get("section_type") == "Abstract")[:2500])
    hints = []
    for b in paper.blocks:
        if b["t"] == "p" and b.get("ref") is None and b["k"] != f.block:
            hints += [s for s in re.split(r"(?<=[.;])\s+", plain(b)) if _HINTS.search(s)]
    return "\n".join(parts + ["ELSEWHERE IN THE PAPER: " + " ".join(hints)[:1200]] if hints else parts)


def second_look(paper: Paper, findings: list[Finding], budget: Budget) -> Optional[list[dict[str, str]]]:
    """One verdict per finding, or None if the model was not asked."""
    batch = findings[:5]
    contexts = [flag_context(paper, f) for f in batch]
    user = "\n\n".join(f"FLAG {i}: {f.claim}\nFLAGGED WORDS: {f.quote[:600]}\nCONTEXT:\n{c}" for i, (f, c) in enumerate(zip(batch, contexts), 1))
    raw = budget.ask(SECOND, user[:19000], "second_look")
    if raw is None:
        return None
    out = [{"verdict": "unclear", "reason": "", "quote": ""} for _ in findings]
    checks = raw.get("checks")
    for c in checks if isinstance(checks, list) else []:
        if not isinstance(c, dict) or not str(c.get("flag", "")).isdigit() or not 1 <= int(c["flag"]) <= len(batch):
            continue
        i = int(c["flag"]) - 1
        verdict, quote, reason = str(c.get("verdict", "")).lower(), normalise(str(c.get("quote", ""))), normalise(str(c.get("reason", "")))[:260]
        if verdict not in VERDICTS or CONDUCT.search(reason):
            continue
        if verdict in ("explained", "misread") and (len(quote.split()) < 3 or _flat(quote) not in _flat(contexts[i])):
            verdict, quote = "unclear", ""  # an explanation must be visible in the paper
        out[i] = {"verdict": verdict, "reason": reason, "quote": quote if verdict in ("explained", "misread") else ""}
    return out
