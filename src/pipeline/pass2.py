#!/usr/bin/env python3
"""Pass 2: checks on figures and data files, on this machine only, with open-source tools (config/test_ladder.yaml).

Works on archived paper folders (src/pipeline/assets.py), in one of two ways:
  * on folders still staged here, just before they are packed (assets.run calls staged()), which costs no download;
  * for papers already on Drive, one archive at a time (`catch-up`): download it, check it, delete the copy. Drive is
    cold storage: nothing is read from it file by file.
Each paper's record (~/risdata/assets/assets.db, table pass2) says which check and version ran, what was read and what
was not, so a newer version of a check knows which papers still need it. Findings go to the project database with ids
"<paper>-p2-<check>-<n>", which pass 1 leaves alone when it re-checks a paper.

    python3 src/pipeline/pass2.py staged                    # check folders waiting to be packed
    python3 src/pipeline/pass2.py catch-up [--archives N]   # archives on Drive not yet checked with the current version
    python3 src/pipeline/pass2.py status
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Optional

MAIN_DIR = Path(__file__).resolve().parents[2]
for p in (MAIN_DIR / "src", MAIN_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pipeline import capacity  # noqa: E402
from pipeline import assets  # noqa: E402
from pipeline.paper_text import paper_url  # noqa: E402
from pipeline.tracker_db import DEFAULT_DB_PATH, add_finding, connect_rw, utc_now_iso  # noqa: E402
from state_machine import validate_transition  # noqa: E402

CHECKS = ("seeded_random_files",)
WORKERS = max(1, min(10, (os.cpu_count() or 2) - 2))


def _check():
    from detectors import seeded_random_files
    return seeded_random_files


def connect() -> sqlite3.Connection:
    """Pass-2 records, in their own file so they never hold a lock that the archive run is waiting for."""
    path = assets.ASSET_DIR / "pass2.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS pass2 (pid TEXT, check_name TEXT, version TEXT, at TEXT, files_read INT,
                  files_unread INT, tables INT, columns INT, hits INT, declared INT, errors TEXT, declared_hits TEXT, PRIMARY KEY (pid, check_name))""")
    return db


def _one(folder: str) -> dict[str, Any]:
    """Run the checks on one folder (in a worker process)."""
    d = Path(folder)
    try:
        index = json.loads((d / "index.json").read_text(encoding="utf-8"))
        check = _check()
        findings, stats = check.check_folder(d, index)
        return {"pid": d.name, "findings": [f.__dict__ for f in findings], "stats": stats, "version": check.VERSION}
    except Exception as exc:  # noqa: BLE001 - one paper must not stop the rest
        return {"pid": d.name, "error": f"{type(exc).__name__}: {str(exc)[:200]}", "version": _check().VERSION}


def _store(main: sqlite3.Connection, rec: sqlite3.Connection, r: dict[str, Any]) -> int:
    pid, name = r["pid"], CHECKS[0]
    if "error" in r:
        # "failed:<version>": not counted as checked, and not retried (which would mean downloading its whole archive
        # again) until the check's version changes.
        rec.execute("INSERT OR REPLACE INTO pass2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (pid, name, f"failed:{r['version']}", utc_now_iso(), 0, 0, 0, 0, 0, 0, r["error"], "[]"))
        return 0
    s, fs = r["stats"], r["findings"]
    main.execute("DELETE FROM findings WHERE paper_id = ? AND finding_id LIKE ?", (pid, f"{pid}-p2-{name}-%"))
    for i, f in enumerate(fs, 1):
        add_finding(main, finding_id=f"{pid}-p2-{name}-{i}", paper_id=pid, finding_type=f["kind"], detector_name=f["detector"],
                    detector_version=f["version"], tier=f["tier"], score=f["score"], threshold=f["threshold"], location=f["label"],
                    review_state="CANDIDATE", evidence=f["evidence"],
                    source_context={"block": "", "section": "Supplementary material", "section_type": "Supplement", "quote": f["quote"][:900],
                                    "claim": f["claim"], "second_look": None, "oa_url": paper_url(pid), "pass": 2,
                                    "file": f["evidence"].get("file"), "archive_version": r.get("archive_version", "")})
    if fs:
        row = main.execute("SELECT state FROM papers WHERE paper_id = ?", (pid,)).fetchone()
        if row and row[0] == "NO_SIGNAL":  # the same path pass 1 takes when it re-checks a paper
            state = "QUEUED"
            for to in ("FETCHED", "SCREENED", "CANDIDATE"):
                validate_transition(pid, state, to, MAIN_DIR / "approvals")
                state = to
            main.execute("UPDATE papers SET state = ?, updated_at = ? WHERE paper_id = ?", (state, utc_now_iso(), pid))
    rec.execute("INSERT OR REPLACE INTO pass2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, name, r["version"], utc_now_iso(), s["files_read"], len(s["files_unread"]), s["tables"], s["columns"], len(fs),
                 int(s["declared"]), "; ".join(s["errors"])[:500], json.dumps(s.get("declared_hits", []))))
    return len(fs)


def check_folders(folders: list[Path], quiet: bool = False) -> dict[str, int]:
    if not folders:
        return {"papers": 0, "hits": 0, "errors": 0}
    main, rec = connect_rw(DEFAULT_DB_PATH), connect()
    out = {"papers": 0, "hits": 0, "errors": 0, "columns": 0}
    t = time.time()
    with ProcessPoolExecutor(capacity.workers(WORKERS)) as pool:
        for r in pool.map(_one, [str(f) for f in folders], chunksize=4):
            out["hits"] += _store(main, rec, r)
            out["papers"] += 1
            out["errors"] += "error" in r
            out["columns"] += r.get("stats", {}).get("columns", 0)
            main.commit()  # one paper at a time: pass 1 and the archive run write to these databases too
            rec.commit()
    main.commit()
    rec.commit()
    if not quiet:
        print(f"pass 2: {out['papers']} papers, {out['columns']} columns tested, {out['hits']} matches, {out['errors']} errors, {time.time() - t:.0f} s", flush=True)
    return out


def due(pids: Iterable[str]) -> list[str]:
    """Papers not yet checked with the current version of every pass-2 check."""
    current = {n: _check().VERSION for n in CHECKS}
    done = {(p, c) for p, c, v in connect().execute("SELECT pid, check_name, version FROM pass2") if v in (current.get(c), f"failed:{current.get(c)}")}
    return [p for p in pids if any((p, c) not in done for c in CHECKS)]


def staged() -> dict[str, int]:
    """Check staged folders before they are packed."""
    root = assets.ASSET_DIR / "staging"
    folders = [d for d in sorted(root.iterdir()) if (d / "index.json").is_file()] if root.is_dir() else []
    todo = set(due([d.name for d in folders]))
    return check_folders([d for d in folders if d.name in todo])


def catch_up(archives: int = 1, remote: str = assets.REMOTE) -> None:
    """Archives on Drive whose papers still need a pass-2 check: one at a time, download, check, delete.
    Only one catch-up runs at a time. It may run beside an archive run: its records are in their own file, it only reads
    the archive list, and it writes to the project database one paper at a time."""
    import fcntl
    assets.ASSET_DIR.mkdir(parents=True, exist_ok=True)
    lock = (assets.ASSET_DIR / "pass2.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another pass 2 catch-up is running", flush=True)
        return
    db = assets.connect()
    names = [r[0] for r in db.execute("SELECT name FROM packs WHERE state='uploaded' ORDER BY name")]
    work = assets.ASSET_DIR / "pass2_work"
    for name in names:
        if archives <= 0 or capacity.paused():
            break
        pids = [r[0] for r in db.execute("SELECT pid FROM papers WHERE pack = ?", (name,))]
        if not due(pids):
            continue
        archives -= 1
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            assets._rclone("copyto", f"{remote}/packs/{name}.tar", str(work / f"{name}.tar"))
            md5 = db.execute("SELECT md5 FROM packs WHERE name = ?", (name,)).fetchone()[0]
            if assets._md5(work / f"{name}.tar") != md5:
                raise RuntimeError(f"{name}: downloaded copy differs from the recorded MD5")
            with tarfile.open(work / f"{name}.tar") as tar:
                tar.extractall(work / "x", filter="data")
            (work / f"{name}.tar").unlink()
            todo = set(due(pids))
            print(f"{name}: ", end="", flush=True)
            check_folders([d for d in sorted((work / "x").iterdir()) if d.name in todo])
        finally:
            shutil.rmtree(work, ignore_errors=True)


def validate(n: int = 300, seed: int = 21) -> dict[str, Any]:
    """Planted columns in every format the check reads, and columns from seeds outside the stored list. Writes the card."""
    import io
    import random
    import tempfile
    import zipfile
    sys.path.insert(0, str(MAIN_DIR / "tests"))
    from test_pass2 import docx, folder, pdf, xlsx  # the same file builders the tests use
    from detectors import seeded_random
    check = _check()
    rng = random.Random(seed)
    formats = ["xlsx", "csv", "docx", "zip"] + (["pdf"] if shutil.which("pdftotext") else [])
    result: dict[str, Any] = {"planted": {f: [0, 0] for f in formats}, "correct": {f: [0, 0] for f in formats}}
    with tempfile.TemporaryDirectory() as d:
        for planted in (True, False):
            for k in range(n):
                fmt = formats[k % len(formats)]
                make = seeded_random.SOURCES[rng.choice(list(seeded_random.SOURCES))][1]
                s = rng.choice((0, 1, 2, 10, 42, 100, 123, 1234, 2020, rng.randrange(10000))) if planted else rng.randrange(10**7, 10**9)
                size, at = rng.randrange(10, 61), rng.randrange(40)
                mu, sd = rng.uniform(1, 200), rng.uniform(0.5, 30)
                z = [mu + sd * float(v) for v in make(s, 256)[at:at + size]]
                dec = None if fmt in ("xlsx", "csv") and rng.random() < 0.5 else rng.choice((1, 2, 3))
                vals = [repr(v) if dec is None else f"{v:.{dec}f}" for v in z]
                if fmt == "xlsx":
                    data = xlsx([vals])
                elif fmt == "docx":
                    data = docx(vals)
                elif fmt == "pdf":
                    data = pdf(["Sample      Value"] + [f"S{i + 1:<10} {v}" for i, v in enumerate(vals[:60])])
                elif fmt == "zip":
                    b = io.BytesIO()
                    with zipfile.ZipFile(b, "w") as zf:
                        zf.writestr("data/values.csv", "value\n" + "\n".join(vals))
                    data = b.getvalue()
                else:
                    data = ("id,value\n" + "\n".join(f"{i},{v}" for i, v in enumerate(vals))).encode()
                root = Path(d) / f"{planted}-{k}"
                findings, _ = check.check_folder(root, folder(root, {f"s.{fmt}": data}))
                cell = result["planted" if planted else "correct"][fmt]
                cell[0] += bool(findings)
                cell[1] += 1
    write_card(result)
    return result


def write_card(result: dict[str, Any]) -> None:
    check = _check()
    rows = []
    for kind, label in (("planted", "Planted: 10 to 60 values from a common seed"), ("correct", "Values from other seeds, should not be flagged")):
        for fmt, (hit, n) in result[kind].items():
            rows.append(f"| {label}, in {fmt} | {hit} of {n} ({100 * hit / n:.1f}%) |")
    done = status(quiet=True)["checks"]
    real = next((c for c in done if c["version"] == check.VERSION), None)
    if real:
        rows.append(f"| Archived papers checked so far | {real['papers']:,}: {real['columns']:,} columns, {real['hits']} flagged, {real['declared_with_match'] or 0} matches in papers that say they simulate |")
    card = f"""# {check.NAME} {check.VERSION}

**Status:** development, pass 2. Not approved for the preregistered sample (Gate G1 needs a person to accept this card).
**Signal tier:** {check.TIER}

## What it does

{check.__doc__.strip()}

## Measured performance

| Test | Flagged |
|---|---|
{chr(10).join(rows)}

Spreadsheets stored at full precision are rounded to {check.SIG} significant figures; half of the planted spreadsheet and
CSV columns were full precision, the rest printed with 1 to 3 decimals.

## Limits

Old binary formats (.xls, .doc, .ppt), statistics packages' files and images are not read; they are counted as unread.
PDF tables are found from the page layout, so columns that are not lined up, or that wrap, are missed. Runs of fewer than
8 numbers, and columns with mostly one-digit values, are not tested. Charts are not read yet. A match shows where the
numbers came from, not why.

Regenerate with `python3 src/pipeline/pass2.py validate`.
"""
    (MAIN_DIR / "detectors" / check.NAME / "CARD.md").write_text(card, encoding="utf-8")


def status(quiet: bool = False) -> dict[str, Any]:
    rec = connect()
    rows = rec.execute("SELECT check_name, version, COUNT(*), SUM(files_read), SUM(files_unread), SUM(columns), SUM(hits), SUM(declared), "
                       "SUM(errors != ''), SUM(declared_hits != '[]') FROM pass2 GROUP BY check_name, version").fetchall()
    out = [dict(zip(("check", "version", "papers", "files_read", "files_unread", "columns", "hits", "declared", "with_errors", "declared_with_match"), r)) for r in rows]
    if not quiet:
        print(json.dumps(out, indent=1))
    return {"checks": out}


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("staged")
    c = sub.add_parser("catch-up")
    c.add_argument("--archives", type=int, default=1)
    sub.add_parser("status")
    sub.add_parser("validate", help="planted and clean columns in every format; writes the card")
    a = ap.parse_args(argv)
    if a.cmd == "staged":
        staged()
    elif a.cmd == "catch-up":
        catch_up(a.archives)
    elif a.cmd == "validate":
        print(json.dumps(validate(), indent=1))
    else:
        status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
