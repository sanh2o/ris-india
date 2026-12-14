#!/usr/bin/env python3
"""OpenRouter step for notices that *describe* a place in a paper without naming a figure, table or section.

Local rules (paper_text.extract_mentions) always run first; only what they cannot resolve comes here.
The model picks from the paper's own outline, and an answer is kept only if its quote is verbatim in the
notice and its place exists. Calls go through llm_client (cached, data_collection deny, USD 10/month cap).
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

import requests

from pipeline.llm_client import LLMBudgetOrPolicyError, call_openrouter
from pipeline.paper_text import CONDUCT, Paper, clean, extract_mentions, split_sentences

SYSTEM = (
    "You match the wording of a published journal notice to the place in the paper it talks about. "
    "You get the notice and a numbered outline of the paper (section headings, figure and table captions). "
    'Return JSON only: {"matches": [{"id": "b12", "quote": "words copied exactly from the notice"}]}. '
    "Add a match only when the notice describes specific content (a particular image type, experiment, sample, dataset, "
    "table or passage) that one outline item clearly contains and no other item fits equally well. "
    "General concerns such as peer review, authorship, citations, unreliable data or unspecified images, figures or text overlap get no match: "
    'return {"matches": []}. Never guess. At most 3 matches. Each quote is 4 to 40 consecutive words of the notice.'
)
# Who agreed, who replied and who investigated say nothing about a place in the paper; dropping them also drops most names.
_PROCESS = re.compile(r"\b(agree[sd]?|disagree[sd]?|respond(ed)?|correspondence|contacted|apologi[sz]e|did not (reply|respond)|stated? (explicitly )?whether|license|copyright)\b", re.I)
_SPECIFIC = re.compile(
    r"\b(images?|figures?|panels?|blots?|bands?|gels?|lanes?|spectr\w+|diffract\w+|xrd|ftir|nmr|sem|tem|microscop\w+|micrographs?|histolog\w+|"
    r"patterns?|curves?|plots?|graphs?|tables?|dataset|paragraphs?|passages?|equations?|cells?|assays?|patients?|samples?|structures?|crystal\w*|sequences?|text|data|values)\b", re.I)


def relevant(notice: str) -> str:
    text = clean(notice)
    keep = [text[a:b].strip() for a, b in split_sentences(text) if not _PROCESS.search(text[a:b]) and not CONDUCT.search(text[a:b])]
    return " ".join(s for s in keep if _SPECIFIC.search(s))[:5000]


def outline(paper: Paper) -> str:
    lines = []
    for b in paper.blocks:
        if b["t"] == "h":
            lines.append(f"[{b['k']}] Section: {b['section'][:140]}")
        elif b["t"] in ("figure", "table"):
            lines.append(f"[{b['k']}] {b['label']}: {b['caption'][:260]}")
    return "\n".join(lines)[:13000]


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s).lower().strip()


def accept(raw: str, notice: str, paper: Paper) -> list[dict[str, Any]]:
    """Keep only answers that check out against the notice and the paper."""
    try:
        matches = json.loads(raw).get("matches", [])
    except (ValueError, AttributeError, TypeError):
        return []
    blocks = {b["k"]: b for b in paper.blocks if b["t"] in ("h", "figure", "table")}
    out, used = [], set()
    for m in matches if isinstance(matches, list) else []:
        if not isinstance(m, dict):
            continue
        block, q = blocks.get(str(m.get("id", "")).strip("[] ")), clean(str(m.get("quote", "")))
        if not block or block["k"] in used or len(q.split()) < 4 or _norm(q) not in _norm(notice) or not _SPECIFIC.search(q) or CONDUCT.search(q):
            continue
        if any(x["elsewhere"] for x in extract_mentions(q)):  # the quote points at a numbered figure in some other paper
            continue
        used.add(block["k"])
        label = block["title"] if block["t"] == "h" else block["label"]
        out.append({"label": label[:80].rstrip("."), "kind": {"h": "section"}.get(block["t"], block["t"]), "num": "", "quotes": [q], "by": "ai", **paper._hit(block)})
    return out[:3]


def match(notice: str, paper: Paper, live: bool, usage: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
    """None means 'not asked' (nothing specific to match, or not cached and not live)."""
    text = relevant(notice)
    if not text:
        return None
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"NOTICE\n{text}\n\nPAPER OUTLINE\n{outline(paper)}"}]
    try:
        r = call_openrouter(messages, task="match_notice_to_place", session="issue-index", max_tokens=2500, live=live)
    except (LLMBudgetOrPolicyError, requests.RequestException, KeyError, ValueError) as exc:
        if live:
            usage["errors"] = usage.get("errors", 0) + 1
            usage["last_error"] = str(exc)[:200]
        return None
    usage["asked"] = usage.get("asked", 0) + 1
    if not r["cache_hit"]:
        usage["new_calls"] = usage.get("new_calls", 0) + 1
        usage["usd"] = usage.get("usd", 0.0) + float((r.get("usage") or {}).get("cost") or 0)
    if r.get("finish_reason") == "length":
        usage["cut_off"] = usage.get("cut_off", 0) + 1
    return accept(r.get("content") or "", notice, paper)
