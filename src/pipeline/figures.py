#!/usr/bin/env python3
"""Pass 2, level 5, in development: repeated photographs in figures (detectors/figure_reuse), one archive at a time.

PRIVATE. Results go only to ~/risdata/assets/figures.db. Nothing here writes to the project database, so nothing reaches
the dashboard or the public site. Run by hand; it is not in six_hourly.sh. Moving results on is the owner's decision.

    ~/risdata/venv/bin/python3 src/pipeline/figures.py catch-up [--archives N]   # archives not yet checked with this version
    ~/risdata/venv/bin/python3 src/pipeline/figures.py status
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")  # one thread per worker process; more only makes them compete

import argparse  # noqa: E402
import fcntl  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
import tarfile  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ProcessPoolExecutor  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

MAIN_DIR = Path(__file__).resolve().parents[2]
for p in (MAIN_DIR / "src", MAIN_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pipeline import assets, capacity  # noqa: E402

WORKERS = 6


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(assets.ASSET_DIR / "figures.db", timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS papers (pid TEXT PRIMARY KEY, version TEXT, at REAL, images INT, panels INT, photos INT, flags INT, set_apart INT, error TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS matches (pid TEXT, status TEXT, label TEXT, claim TEXT, ncc REAL, evidence_json TEXT)")
    return db


def _one(folder: str) -> dict[str, Any]:
    from detectors import figure_reuse as check
    d = Path(folder)
    try:
        found, stats = check.check_folder(d, json.loads((d / "index.json").read_text(encoding="utf-8")))
        return {"pid": d.name, "version": check.VERSION, "found": [f.__dict__ for f in found], "stats": stats}
    except Exception as exc:  # noqa: BLE001 - one paper must not stop the rest
        return {"pid": d.name, "version": check.VERSION, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def store(db: sqlite3.Connection, r: dict[str, Any]) -> None:
    s, found = r.get("stats", {}), r.get("found", [])
    apart = s.get("explained", [])
    db.execute("DELETE FROM matches WHERE pid = ?", (r["pid"],))
    db.executemany("INSERT INTO matches VALUES (?,?,?,?,?,?)",
                   [(r["pid"], "flag", f["label"], f["claim"], f["score"], json.dumps(f["evidence"])) for f in found]
                   + [(r["pid"], "set apart: " + e["why"], "", "", e["ncc"], json.dumps(e)) for e in apart])
    db.execute("INSERT OR REPLACE INTO papers VALUES (?,?,?,?,?,?,?,?,?)",
               (r["pid"], r["version"], time.time(), s.get("images", 0), s.get("panels", 0), s.get("photos", 0), len(found), len(apart),
                r.get("error", "") or "; ".join(s.get("errors", []))[:500]))
    db.commit()


def check_folders(folders: list[Path], db: sqlite3.Connection) -> None:
    t, n, flagged, errors = time.time(), 0, 0, 0
    with ProcessPoolExecutor(capacity.workers(WORKERS)) as pool:
        for r in pool.map(_one, [str(f) for f in folders], chunksize=2):
            store(db, r)
            n, flagged, errors = n + 1, flagged + bool(r.get("found")), errors + ("error" in r)
    print(f"{n} papers, {flagged} flagged, {errors} errors, {time.time() - t:.0f} s", flush=True)


def catch_up(archives: int) -> None:
    from detectors import figure_reuse as check
    lock = (assets.ASSET_DIR / "figures.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another figure run is in progress", flush=True)
        return
    db, listing = connect(), assets.connect()
    work = assets.ASSET_DIR / "figures_work"
    for name, md5 in listing.execute("SELECT name, md5 FROM packs WHERE state='uploaded' ORDER BY name").fetchall():
        if archives <= 0 or capacity.paused() or not assets.disk_ok():
            break
        done = {p for p, in db.execute("SELECT pid FROM papers WHERE version = ?", (check.VERSION,))}
        todo = {p for p, in listing.execute("SELECT pid FROM papers WHERE pack = ?", (name,))} - done
        if not todo:
            continue
        archives -= 1
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            tar_path = work / f"{name}.tar"
            assets._rclone("copyto", f"{assets.REMOTE}/packs/{name}.tar", str(tar_path))
            if assets._md5(tar_path) != md5:
                raise RuntimeError(f"{name}: downloaded copy differs from the recorded MD5")
            with tarfile.open(tar_path) as tar:
                tar.extractall(work / "x", filter="data")
            tar_path.unlink()
            print(f"{name}: ", end="", flush=True)
            check_folders([d for d in sorted((work / "x").iterdir()) if d.name in todo], db)
        finally:
            shutil.rmtree(work, ignore_errors=True)


def status() -> None:
    db = connect()
    print(json.dumps({"papers": dict(db.execute("SELECT version, COUNT(*) FROM papers GROUP BY 1")),
                      "flagged_papers": db.execute("SELECT COUNT(*) FROM papers WHERE flags > 0").fetchone()[0],
                      "errors": db.execute("SELECT COUNT(*) FROM papers WHERE error != ''").fetchone()[0],
                      "matches": dict(db.execute("SELECT status, COUNT(DISTINCT pid) FROM matches GROUP BY 1"))}, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("catch-up", "status"))
    ap.add_argument("--archives", type=int, default=1)
    a = ap.parse_args()
    catch_up(a.archives) if a.command == "catch-up" else status()
