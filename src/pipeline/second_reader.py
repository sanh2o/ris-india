#!/usr/bin/env python3
"""Second AI reader: Claude Haiku through the local `claude` command line (the owner's Claude plan; no OpenRouter money).

It answers the abstract-against-body prompt (ai_checks.number_mismatch) for papers the OpenRouter budget has not reached:
exactly the prompt DeepSeek gets, sent with no tools and no MCP servers. DeepSeek keeps the flagged papers; this takes the
unflagged waiting papers, highest priority first. Each answer is stored in data/interim/reader_answers/<paper>.json with the
request digest and the model; ai_checks uses it only while the paper's prompt has the same digest, through the same
acceptance rules (accept_mismatch), and each finding records the model in evidence["reader"]. The next screen run stores the
results (screen.choose_for_ai takes up to READER_PER_RUN answered papers a run). Second looks at flags stay with DeepSeek.

Papers whose abstract numbers all appear in the body need no call (number_mismatch returns no finding without asking);
they get a stored "no call needed" answer so the screen marks them read.

Pilot, 2026-12-15 (DECISIONS.md): 40 papers DeepSeek had read, 20 flagged and 20 not. Haiku gave the same accepted findings on
30 of 40, flagged 15 of DeepSeek's 20 (11 identical) and 1 of the 20 clean ones; 5.4 s median per paper, 8 side by side.

  python3 src/pipeline/second_reader.py run --papers 2000 --parallel 8
  python3 src/pipeline/second_reader.py status
"""
from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from pipeline import ai_checks, priority  # noqa: E402
from pipeline.paper_text import Paper, load_article  # noqa: E402
from pipeline.tracker_db import DEFAULT_DB_PATH, connect_rw  # noqa: E402

MAIN = Path(__file__).resolve().parents[2]
USAGE = MAIN / "logs" / "reader_usage.csv"
LOCK = MAIN / "data" / "interim" / "second_reader.lock"
MODEL = "haiku"
TIER = "Development"
OPEN_STATES = ("NO_SIGNAL", "CANDIDATE", "AGENT_TRIAGED")
STOP_AFTER_ERRORS = 10  # in a row: plan limit reached or the command line is failing


def waiting(db: Path = DEFAULT_DB_PATH) -> list[str]:
    """Unflagged papers the abstract check has not read and the second reader has not answered, highest priority first."""
    score, done = priority.load(), ai_checks.reader_ids()
    c = connect_rw(db)
    rows = c.execute(f"SELECT paper_id, findings_count n, detectors_run_json ran FROM papers WHERE tier = ? AND state IN ({','.join('?' * len(OPEN_STATES))})",
                     (TIER, *OPEN_STATES)).fetchall()
    c.close()
    todo = [r["paper_id"] for r in rows if not r["n"] and ai_checks.NAME not in json.loads(r["ran"] or "[]") and r["paper_id"] not in done]
    return sorted(todo, key=lambda p: -score.get(p, 50))


def save(pid: str, record: dict) -> None:
    ai_checks.READER_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ai_checks.READER_DIR / f".{pid}.tmp"
    tmp.write_text(json.dumps(record))
    os.replace(tmp, ai_checks.READER_DIR / f"{pid}.json")


def ask(system: str, user: str) -> dict:
    r = subprocess.run(["claude", "-p", "--model", MODEL, "--system-prompt", system, "--tools", "", "--strict-mcp-config",
                        "--no-session-persistence", "--output-format", "json"], input=user, capture_output=True, text=True, timeout=600)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return {"is_error": True, "result": "", "error": (r.stderr or r.stdout)[-300:]}
    return d if isinstance(d, dict) else {"is_error": True, "result": ""}


def answer_json(text: str):
    t = (text or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        out = json.loads(t)
    except ValueError:
        return None
    return out if isinstance(out, dict) and isinstance(out.get("mismatches"), list) else None


def read_one(pid: str) -> str:
    art = load_article(pid)
    if art is None:
        return "no_text"
    paper = Paper(art, pid)
    got = ai_checks.mismatch_input(paper)
    if not got or not ai_checks.unmatched_numbers(paper, got[0]):
        save(pid, {"model": "none", "digest": None, "answer": None, "why": "no call needed"})
        return "no_call"
    abstract, _, text = got
    user = f"ABSTRACT\n{abstract}\n\nRESULTS AND TABLES\n{text}"
    t = time.time()
    d = ask(ai_checks.MISMATCH, user)
    out = answer_json(d.get("result", ""))
    if d.get("is_error") or out is None:
        return "error"
    model = next(iter(d.get("modelUsage") or {}), MODEL)
    save(pid, {"model": model, "digest": ai_checks.prompt_digest(ai_checks.MISMATCH, user), "answer": out, "read_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    u = d.get("usage") or {}
    new = not USAGE.exists()
    with USAGE.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp", "paper_id", "model", "input_tokens", "output_tokens", "list_price_usd", "seconds"])
        w.writerow([time.strftime("%Y-%m-%dT%H:%M:%S"), pid, model, sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                    int(u.get("output_tokens") or 0), f"{float(d.get('total_cost_usd') or 0):.6f}", round(time.time() - t, 1)])
    return "flagged" if out["mismatches"] else "read"


def run(papers: int, parallel: int) -> dict:
    todo, done, streak, t = waiting()[:papers], {}, 0, time.time()
    with ThreadPoolExecutor(parallel) as ex:
        futures = [ex.submit(read_one, p) for p in todo]
        for i, fu in enumerate(futures, 1):
            try:
                r = fu.result()
            except Exception as exc:  # noqa: BLE001 - one paper must not stop the rest
                r = "error"
                print(f"error: {type(exc).__name__}: {str(exc)[:120]}", file=sys.stderr)
            done[r] = done.get(r, 0) + 1
            streak = streak + 1 if r == "error" else 0
            if streak >= STOP_AFTER_ERRORS:
                print(f"{streak} errors in a row: stopping (plan limit or command-line failure)", file=sys.stderr)
                for f in futures:
                    f.cancel()
                break
            if i % 500 == 0:
                print(f"{i}/{len(todo)} {done} {time.time() - t:.0f} s", flush=True)
    print(f"{sum(done.values())} papers: {done}, {time.time() - t:.0f} s", flush=True)
    return done


def status() -> None:
    files = [json.loads(f.read_text()) for f in ai_checks.READER_DIR.glob("*.json")] if ai_checks.READER_DIR.is_dir() else []
    read = [d for d in files if d.get("answer") is not None]
    print(json.dumps({"answered": len(files), "read_by_model": len(read), "no_call_needed": len(files) - len(read),
                      "with_proposed_mismatch": sum(bool(d["answer"].get("mismatches")) for d in read), "waiting": len(waiting())}))
    if USAGE.exists():
        rows = list(csv.DictReader(USAGE.open()))
        print(f"{len(rows)} calls, {sum(int(r['input_tokens']) for r in rows):,} input and {sum(int(r['output_tokens']) for r in rows):,} output tokens, "
              f"list-price equivalent ${sum(float(r['list_price_usd']) for r in rows):.2f} (on the Claude plan, not OpenRouter)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["run", "status"])
    ap.add_argument("--papers", type=int, default=1000, help="most waiting papers to take in this run")
    ap.add_argument("--parallel", type=int, default=8)
    a = ap.parse_args()
    if a.step == "status":
        status()
        return 0
    with LOCK.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another second-reader run is in progress")
            return 0
        run(a.papers, a.parallel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
