#!/usr/bin/env python3
"""RIS-India's own screen: collect, parse, clean, check, second look, store.

  screen.py frame              list every open-access PubMed Central paper with an affiliation in India, 2015-2025
  screen.py run --papers 500   take the next papers through every step
  screen.py status             counts so far

This is the DEVELOPMENT corpus, used to build and test the detectors. The first 2,642 papers were a fixed-seed random
draw; since 2026-12-14 papers are taken by priority (priority.py), plus a share from arXiv. The preregistered
Tier A/B/C sample is not touched until that plan is frozen, and papers seen here can be excluded from it.
"""
from __future__ import annotations

import argparse
import calendar
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from importlib.util import find_spec
from multiprocessing import get_context
from pathlib import Path
from typing import Any, Optional

MAIN_DIR = Path(__file__).resolve().parents[2]
for p in (str(MAIN_DIR / "src"), str(MAIN_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from detectors import count_percent, ratio_interval, retracted_reference, seeded_random, stats_recompute, text_overlap, tortured_phrases  # noqa: E402
from detectors.common import Finding  # noqa: E402
from pipeline import capacity  # noqa: E402
from pipeline import ai_checks, arxiv_source, journal_impact, priority  # noqa: E402
from pipeline.paper_text import CACHE_DIR, Paper, clean, fetch_articles, fetch_bulk, http_get, load_article, node_text, paper_url, site_name  # noqa: E402
from pipeline.tracker_db import DEFAULT_DB_PATH, add_finding, connect_rw, init_db, log_event, upsert_batch, upsert_paper, utc_now_iso  # noqa: E402
from state_machine import validate_transition  # noqa: E402

INTERIM = MAIN_DIR / "data" / "interim"
FRAME = INTERIM / "frame_development.json.gz"
PRINTS_DB = CACHE_DIR.parents[1] / "fingerprints.db"  # grows to about 1.5 GB, so it stays out of the Drive backup
SEED = "ris-india-development-2026"
YEARS = range(2015, 2026)
TIER = "Development"
FETCH = 160  # papers taken through the steps together
WORKERS = max(1, (os.cpu_count() or 2) - 4)  # leaves cores for everything else this machine runs
AI_CALLS = 32  # OpenRouter requests side by side
DISK_FLOOR_GB = 50  # ANTI_BLOAT.md
LOCAL = (stats_recompute, count_percent, ratio_interval, retracted_reference, tortured_phrases, *((seeded_random,) if find_spec("numpy") else ()))
AI_PAPER_USD = 0.0003  # measured average for the abstract check, rounded up
AI_PICK_USD = AI_PAPER_USD * 0.2  # per paper chosen: only about 16% need a call (the rest have no numbers to compare, or all match); the budget still stops at its cap
READER_PER_RUN = 8000  # papers with a second-reader answer stored per run (re-checks read the local text)
VERSIONS = {d.NAME: d.VERSION for d in (*LOCAL, text_overlap, ai_checks)}
TYPES = {"research-article", "review-article", "systematic-review", "brief-report", "case-report", "rapid-communication", "data-paper", "meta-analysis", "other"}
OPEN_STATES = ("NO_SIGNAL", "CANDIDATE", "AGENT_TRIAGED")  # states software may redo; anything a person has touched stays put

FIELDS = (
    ("psych_social_econ_mgmt", r"psycholog|social sci|econom|business|management|education|tourism|finance|sociolog|humanit|marketing"),
    ("mathematics_theory", r"mathemat|algebra|topolog|fixed point|symmetry \(basel|axioms"),
    ("computer_science", r"comput(?!ational biol)|artificial intell|machine learning|deep learning|neural network|software|informatics|internet of things|blockchain|algorithm|ieee|sensors \(basel"),
    ("physics_engineering", r"physic|engineer|energy|optic|photon|mechan|aerosp|solar|micromachin|heliyon.*(?:heat|flow)|nanofluid|heat transfer|turbine|concrete"),
    ("chemistry_materials", r"chem(?!other|ot)|material|polymer|nano|catal|crystal|rsc adv|acs omega|molecules|corros|spectrosc|synthesis of"),
    ("clinical_pharmacy", r"clinic|patient|surg|pharm|hospital|medic(?!inal plant)|cureus|anaesth|anesth|cancer|oncol|cardio|pediatr|paediatr|ophthal|dermat|dent|orthop|psychiatr|obstet|radiol|nurs|epidemi|public health|diabet|trial|case report|lancet|bmj"),
    ("biomedical_life_sciences", r"bio|gene|genom|cell|microb|plant|protein|molecul|immun|virus|viro|ecolog|agri|veterin|animal|crop|insect|parasit|neuro|toxic|food|nutri|physiol|zoo|botan|environment|plos|scientific reports|frontiers"),
)
_ORG = re.compile(r"universit|institut|college|hospital|centre|center|laborator|academy|council|vidya|school of|AIIMS|IIT|foundation|limited|ltd", re.I)


# ---------------------------------------------------------------- collect

def build_frame() -> list[str]:
    ids: set[str] = set()
    counts = {}
    for y in YEARS:
        for m in range(1, 13):
            term = f'India[Affiliation] AND open access[filter] AND {y}/{m:02d}/01:{y}/{m:02d}/{calendar.monthrange(y, m)[1]}[pdat]'
            r = http_get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", {"db": "pmc", "term": term, "retmode": "json", "retmax": 9999, "tool": "ris-india"}).json()["esearchresult"]
            if int(r["count"]) > len(r["idlist"]):
                raise RuntimeError(f"{y}-{m}: {r['count']} papers but only {len(r['idlist'])} listed")
            ids.update(f"PMC{i}" for i in r["idlist"])
            counts[f"{y}-{m:02d}"] = int(r["count"])
        print(y, len(ids), flush=True)
    order = sorted(ids, key=lambda i: hashlib.sha256(f"{SEED}:{i}".encode()).hexdigest())
    FRAME.write_bytes(gzip.compress(json.dumps({"built_utc": utc_now_iso(), "seed": SEED, "query": "India[Affiliation] AND open access[filter], by month of publication", "months": counts, "order": order}).encode()))
    return order


def frame() -> dict[str, Any]:
    if not FRAME.is_file():
        raise SystemExit("No frame yet. Run: screen.py frame")
    return json.loads(gzip.decompress(FRAME.read_bytes()))


RECHECK = 20000  # most papers rechecked in one run after a detector changes


def queue() -> list[str]:
    """PubMed Central papers by priority score, highest first; by journal impact alone if no scores have been built."""
    order, idx, score = frame()["order"], journal_impact.load(), priority.load()
    if score:
        return sorted(order, key=lambda p: -score.get(p, 0))
    value = [j[1] or 0 for j in idx["journals"]]
    return sorted(order, key=lambda p: -value[idx["papers"][p]] if p in idx["papers"] else 0)


# ---------------------------------------------------------------- parse and clean

def describe(article, paper: Paper) -> dict[str, Any]:
    meta = article.find("./front/article-meta")
    title = node_text(meta.find("./title-group/article-title")) if meta is not None else ""
    journal = node_text(article.find("./front/journal-meta//journal-title"))
    subjects = " ".join(node_text(s) for s in article.findall("./front/article-meta/article-categories//subject"))
    insts = []
    for aff in article.findall("./front/article-meta//aff"):
        text = clean(node_text(aff, skip=("label", "email")))
        if re.search(r"\bIndia\b", text):
            named = [clean(node_text(x)) for x in aff.iter("institution")] or [p.strip() for p in re.split(r"[,;]", text)]
            orgs = [p for p in named if _ORG.search(p)]
            orgs = [re.sub(r"^(?:\d+|[a-z*†‡#])\W*(?=[A-Z])", "", p).strip(" ,;.()") for p in orgs]
            best = next((p for p in orgs if re.search(r"universit|institute|college|hospital|AIIMS", p, re.I)), orgs[0] if orgs else "")
            if best and best[:90] not in insts:
                insts.append(best[:90])
    return {
        "title": title[:500], "venue": journal[:200], "doi": paper.doi.lower(), "year": paper.published.year if paper.published else None,
        "institution_name": "; ".join(insts[:3]), "field_profile": field_of(journal, title, subjects),
    }


def field_of(journal: str, title: str, subjects: str) -> str:
    for text in (journal, f"{title} {subjects}"):  # the journal's name is the better guide; general journals fall through to the title
        if re.search(r"plos one|scientific reports|heliyon|peerj$|f1000|royal society open|data in brief|methodsx", text, re.I):
            continue
        for name, rx in FIELDS:
            if re.search(rx, text, re.I):
                return name
    return "other_unmapped"


# ---------------------------------------------------------------- check

def collect(part: list[str]) -> None:
    """Cache these papers: the bulk dataset first, then NCBI's query service for a few that it lacks."""
    fetch_bulk(part)
    fetch_articles(part)


def local_checks(pmcid: str) -> dict[str, Any] | str:
    """Parse one cached paper and run the checks that need nothing else. Runs in a worker process; an error comes back as text."""
    try:
        article = load_article(pmcid)
        base: dict[str, Any] = {"paper_id": pmcid, "tier": TIER}
        if article is None:
            return {"base": base, "why": "fetch_blocked"}
        paper = Paper(article, pmcid)
        base.update(describe(article, paper))
        lang = (article.get("{http://www.w3.org/XML/1998/namespace}lang") or "en")[:2].lower()
        why = "no_oa" if not paper.has_text else "non_english" if lang != "en" else "unsupported_field" if article.get("article-type", "other") not in TYPES else ""
        if why:
            return {"base": base, "why": why}
        findings: list[Finding] = []
        checked: dict[str, int] = {}
        for d in LOCAL:
            got, checked[d.NAME] = d.run(paper)
            findings += got
        return {"base": base, "paper": paper, "findings": findings, "checked": checked}
    except Exception as exc:
        return f"{type(exc).__name__}: {str(exc)[:160]}"


class Screen:
    def __init__(self, db: Path = DEFAULT_DB_PATH, prints: Path = PRINTS_DB, ai_usd: float = 0.0) -> None:
        init_db(db)
        self.db = connect_rw(db)
        self.prints = sqlite3.connect(str(prints))
        self.prints.execute("PRAGMA journal_mode=WAL")
        self.budget = ai_checks.Budget(ai_usd * 0.8)  # reading abstracts against results
        self.second = ai_checks.Budget(ai_usd * 0.2)  # kept back so every flag gets its second look
        self.stats: Counter[str] = Counter()
        self.batch = ""
        self.ai_ids: set[str] = set()  # papers chosen for the AI reading in this run

    def _move(self, pid: str, now: str, to: str) -> str:
        validate_transition(pid, now, to, MAIN_DIR / "approvals")
        return to

    def many(self, ids: list[str], local, ask) -> Counter:
        """Take papers through every step. `local` and `ask` are map functions: processes for the checks, threads for the AI.

        Only this thread touches the databases, and papers are stored in the order given."""
        done: Counter[str] = Counter()
        ready = []
        for pid, got in zip(ids, local(local_checks, ids)):
            try:
                if isinstance(got, str):
                    raise RuntimeError(got)
                if got.get("why"):
                    self._set_aside(pid, got)
                    done["not_screened"] += 1
                    continue
                more, got["checked"][text_overlap.NAME] = text_overlap.run(got["paper"], self.prints, lambda i: Paper(a, i) if (a := load_article(i)) is not None else None)
                got["findings"] += more
                ready.append((pid, got))
            except Exception as exc:
                self._failed(pid, exc, done)
        for (pid, got), answer in zip(ready, ask(self._ask, [g for _, g in ready])):
            try:
                if isinstance(answer, Exception):
                    raise answer
                self._store(pid, got, *answer)
                done["flagged" if got["findings"] else "no_signal"] += 1
            except Exception as exc:
                self._failed(pid, exc, done)
        return done

    def _failed(self, pid: str, exc: Exception, done: Counter) -> None:
        done["error"] += 1
        log_event(self.db, event_type="screen_error", batch_label=self.batch, tier=TIER, paper_id=pid, detail=f"{type(exc).__name__}: {str(exc)[:160]}", level="error")

    def _set_aside(self, pid: str, got: dict[str, Any]) -> None:
        why = got["why"]
        state = "QUEUED" if why == "fetch_blocked" else self._move(pid, "QUEUED", "FETCHED")
        upsert_paper(self.db, **got["base"], state=self._move(pid, state, f"NOT_SCREENED:{why}"), oa_source="" if why in ("no_oa", "fetch_blocked") else site_name(pid))

    def _ask(self, got: dict[str, Any]):
        """The AI steps for one paper: (abstract check ran, verdicts on the flags)."""
        try:
            ai = ai_checks.number_mismatch(got["paper"], self.budget) if got["base"]["paper_id"] in self.ai_ids else None
            got["findings"] += ai or []
            return ai is not None, ai_checks.second_look(got["paper"], got["findings"], self.second) if got["findings"] else None
        except Exception as exc:
            return exc

    def _store(self, pmcid: str, got: dict[str, Any], ai_ran: bool, looks: Optional[list[dict[str, str]]]) -> None:
        paper, findings, checked = got["paper"], got["findings"], got["checked"]
        flags = [] if ai_ran else ["number_mismatch not run"]
        if ai_ran:
            checked[ai_checks.NAME] = 1
        later = self.db.execute("SELECT COUNT(*) FROM findings WHERE paper_id = ? AND finding_id LIKE ?", (pmcid, f"{pmcid}-p2-%")).fetchone()[0]
        state = self._move(pmcid, self._move(pmcid, "QUEUED", "FETCHED"), "SCREENED")
        state = self._move(pmcid, state, "CANDIDATE" if findings or later else "NO_SIGNAL")
        if looks is not None:
            state = self._move(pmcid, state, "AGENT_TRIAGED")

        # Findings from pass 2 (figures and data files, ids "<paper>-p2-...") belong to that pass and stay.
        self.db.execute("DELETE FROM findings WHERE paper_id = ? AND finding_id NOT LIKE ?", (pmcid, f"{pmcid}-p2-%"))
        run = [n for n in VERSIONS if n in checked]
        upsert_paper(self.db, **got["base"], state=state, detectors_run=run, highest_signal_tier=min((f.tier for f in findings), default=""), findings_count=len(findings),
                     max_score_ratio=max((f.score / f.threshold for f in findings if f.threshold), default=0.0), oa_source=site_name(pmcid), screened_at=utc_now_iso(),
                     detector_versions={n: VERSIONS[n] for n in run}, coverage_flags=flags + [f"{n} checked {c}" for n, c in checked.items()])
        where = {b["k"]: b for b in paper.blocks}
        for i, f in enumerate(findings):
            add_finding(self.db, finding_id=f"{pmcid}-{i + 1}", paper_id=pmcid, finding_type=f.kind, detector_name=f.detector, detector_version=f.version, tier=f.tier, score=f.score, threshold=f.threshold,
                        location=f.label, review_state="AGENT_TRIAGED" if looks else "CANDIDATE", evidence=f.evidence,
                        source_context={"block": f.block, "section": where[f.block]["section"], "section_type": where[f.block]["section_type"], "quote": f.quote[:900], "claim": f.claim, "second_look": looks[i] if looks else None, "oa_url": paper_url(pmcid)})
            self.stats[f.detector] += 1

    @staticmethod
    def _stale(ran: dict[str, str]) -> bool:
        return any(VERSIONS.get(k) != v for k, v in ran.items()) or any(d.NAME not in ran for d in LOCAL)

    def choose_for_ai(self, new: list[str], old: list[str], usd: float) -> list[str]:
        """Pick the papers the AI reads in this run: flagged ones first, then by priority, as many as the money covers.

        Returns stored papers that have to be taken through the steps again for it. Papers it has read already stay in."""
        score = priority.load()
        waiting: dict[str, int] = {p: score.get(p, 50) for p in new}
        for r in self.db.execute(f"SELECT paper_id, findings_count n, detectors_run_json ran FROM papers WHERE tier = ? AND state IN ({','.join('?' * len(OPEN_STATES))})", (TIER, *OPEN_STATES)):
            if ai_checks.NAME in json.loads(r["ran"] or "[]"):
                self.ai_ids.add(r["paper_id"])
            else:
                waiting[r["paper_id"]] = score.get(r["paper_id"], 50) + (100 if r["n"] else 0)
        picked = sorted(waiting, key=lambda p: -waiting[p])[:int(usd / AI_PICK_USD)]
        # Papers the second reader (second_reader.py) has answered cost nothing here; at most READER_PER_RUN a run keeps runs short.
        answered = ai_checks.reader_ids() - set(picked)
        picked += sorted((p for p in waiting if p in answered), key=lambda p: -waiting[p])[:READER_PER_RUN]
        self.ai_ids.update(picked)
        return sorted(set(picked) - set(new) - set(old))

    def redo(self) -> list[str]:
        """Papers checked with an older detector version. Papers a person has reviewed are never redone."""
        q = f"SELECT paper_id, detector_versions_json v FROM papers WHERE tier = ? AND state IN ({','.join('?' * len(OPEN_STATES))})"
        return [r["paper_id"] for r in self.db.execute(q, (TIER, *OPEN_STATES)) if self._stale(json.loads(r["v"]))]


def run(papers: int, ai_usd: float, db: Path = DEFAULT_DB_PATH, prints: Path = PRINTS_DB, order: Optional[list[str]] = None, quiet: bool = False, arxiv: int = 0, workers: int = 0) -> Counter:
    free = shutil.disk_usage(MAIN_DIR).free / 1e9
    if free < DISK_FLOOR_GB:
        raise SystemExit(f"Stopped: {free:.0f} GB free is under the {DISK_FLOOR_GB} GB floor")
    s = Screen(db, prints, ai_usd)
    order = order if order is not None else queue()
    have = {r[0] for r in s.db.execute("SELECT paper_id FROM papers")}
    old = s.redo()
    known = {r[0] for r in s.db.execute("SELECT doi FROM papers WHERE doi != ''")} if arxiv else set()
    extra = [m for m in arxiv_source.frame() if m["id"] not in have and m["doi"] not in known][:arxiv]
    old, new = old[:RECHECK], [p for p in order if p not in have][:papers]
    todo = old + s.choose_for_ai(new + [m["id"] for m in extra], old, s.budget.limit) + new  # rechecks read cached text, so they come on top
    batch, started = f"dev-{utc_now_iso()[:16]}", utc_now_iso()
    s.batch = batch
    total: Counter[str] = Counter()
    note = dict(batch_id=batch, tier=TIER, institution_name="All institutions, highest priority first", field_profile="all", total_target=len(todo) + len(extra), started_at=started)

    def step(part: list[str], seen: int) -> None:
        total.update(s.many(part, local, ask))
        upsert_batch(s.db, **note, status="running", processed=seen)
        s.db.commit()
        s.prints.commit()
        if not quiet:
            print(f"{seen}/{len(todo) + len(extra)} {dict(total)} ai ${s.budget.usd + s.second.usd:.4f}", flush=True)

    with ProcessPoolExecutor(workers or 1, mp_context=get_context("fork")) as cores, ThreadPoolExecutor(AI_CALLS) as calls, ThreadPoolExecutor(2) as pmc, ThreadPoolExecutor(1) as arx:
        if workers:
            list(cores.map(abs, range(workers)))  # start the processes before any thread exists
        local = (lambda f, x: cores.map(f, x, chunksize=4)) if workers else map
        ask = calls.map
        pages = [arx.submit(arxiv_source.fetch, m) for m in extra]  # one request every 15 seconds, as arXiv asks, while the rest goes on
        parts = [todo[a:a + FETCH] for a in range(0, len(todo), FETCH)]
        ahead: deque = deque()
        seen = 0
        for n, part in enumerate(parts):
            if capacity.paused():  # nothing is recorded for the rest, so the next run takes it
                for f in (*ahead, *pages):
                    f.cancel()
                todo, extra = todo[:seen], []
                print(f"Paused after {seen} papers", flush=True)
                break
            while len(ahead) < 6 and n + len(ahead) < len(parts):
                ahead.append(pmc.submit(collect, parts[n + len(ahead)]))
            seen += len(part)
            try:
                ahead.popleft().result()
            except Exception as exc:  # leave these unrecorded so the next run takes them again
                total["fetch_failed"] += len(part)
                log_event(s.db, event_type="fetch_failed", batch_label=batch, tier=TIER, detail=f"{len(part)} papers: {str(exc)[:160]}", level="warning")
                s.db.commit()
                if total["fetch_failed"] >= 5 * FETCH:
                    for f in ahead:
                        f.cancel()
                    break
                continue
            step(part, seen)
        # Everything in the PMC pool has completed. arXiv arrives one paper
        # every 15+ seconds. Process those small groups in the parent only.
        if extra and workers:
            cores.shutdown(wait=True)
            local = map
        group: list[str] = []
        refused = 0
        for n, (m, page) in enumerate(zip(extra, pages), 1):
            if capacity.paused():
                for f in pages:
                    f.cancel()
                extra = extra[:n - 1]
                break
            try:
                page.result()
                group.append(m["id"])
            except Exception as exc:
                refused += 1
                total["fetch_failed"] += 1
                log_event(s.db, event_type="fetch_failed", batch_label=batch, tier=TIER, paper_id=m["id"], detail=str(exc)[:160], level="warning")
                if refused >= 5:  # arXiv is turning us away: stop asking
                    for f in pages:
                        f.cancel()
                    break
            if len(group) == 20 or n == len(extra):
                step(group, len(todo) + n)
                group = []
        if group:
            step(group, len(todo) + n)
    upsert_batch(s.db, **note, status="done", processed=len(todo) + len(extra))
    summary = f"{len(todo) + len(extra)} papers ({len(extra)} from arXiv): {total['no_signal']} no signal, {total['flagged']} flagged, {total['not_screened']} not screened, {total['error']} errors, {total['fetch_failed']} fetch failures; AI {s.budget.calls + s.second.calls} calls ${s.budget.usd + s.second.usd:.4f}, {s.budget.errors + s.second.errors} errors, {s.budget.cut_off + s.second.cut_off} cut off"
    log_event(s.db, event_type="batch_done", batch_label=batch, tier=TIER, detail=summary)
    s.db.commit()
    print(summary, dict(s.stats), s.budget.last_error or s.second.last_error, flush=True)
    s.db.close()
    s.prints.close()
    return total


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("frame", "run", "status"))
    ap.add_argument("--papers", type=int, default=100)
    ap.add_argument("--arxiv", type=int, default=0, help="also take this many arXiv papers, 15 seconds each")
    ap.add_argument("--ai-usd", type=float, default=0.0, help="most to spend on OpenRouter in this run; 0 means local detectors only")
    a = ap.parse_args()
    if a.step == "frame":
        print(len(build_frame()), "papers in the frame")
    elif a.step == "status":
        c = connect_rw()
        for r in c.execute("SELECT state, COUNT(*) n FROM papers GROUP BY 1 ORDER BY 2 DESC"):
            print(f"{r['n']:>7} {r['state']}")
    else:
        with (INTERIM / "screen.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Another run is in progress")
                return 0
            t = time.time()
            run(a.papers, a.ai_usd, arxiv=a.arxiv, workers=capacity.workers(WORKERS))
            print(f"{time.time() - t:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
