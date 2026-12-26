#!/usr/bin/env python3
"""Unified Pass 2/3 local figure pipeline:
  1. Finishes within-paper figure reuse (`figures.db`) for any unchecked archive (00165..00211).
  2. Renders private side-by-side JPEG triage thumbnails (`~/risdata/assets/triage_thumbs/`) for
     clean high-priority within-paper matches in `figures.db`.
  3. Indexes photographic panels across ALL 211 archives into `~/risdata/assets/cross_figures.db`
     (Phase 4 cross-paper photograph reuse, 64-dim AC-DCT + 70% center-crop, $0 API spend).
  4. Runs Stage 2 exact 8-dihedral cross-paper candidate search + Stage 3 SIFT/RANSAC/NCC pixel
     verification with side-by-side comparison thumbnails (`~/risdata/assets/cross_triage_thumbs/`).

STRICTLY PRIVATE: writes only to `~/risdata/assets/` and `~/risdata/triage/`. Never writes to
`main/data/interim/ris_pipeline.db`, `main/docs/`, or GitHub. Never stores author names (S1).
Streams one 1,000-paper archive at a time from Google Drive, verifies MD5, and deletes temp copies.

Usage:
    ~/risdata/venv/bin/python3 main/src/pipeline/cross_figures.py index [--archives 999]
    ~/risdata/venv/bin/python3 main/src/pipeline/cross_figures.py search [--threshold 0.93]
    ~/risdata/venv/bin/python3 main/src/pipeline/cross_figures.py verify [--max-pairs 2000]
    ~/risdata/venv/bin/python3 main/src/pipeline/cross_figures.py run-all
    ~/risdata/venv/bin/python3 main/src/pipeline/cross_figures.py status
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")

import argparse  # noqa: E402
import fcntl  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
import tarfile  # noqa: E402
import time  # noqa: E402
from collections import defaultdict  # noqa: E402
from concurrent.futures import ProcessPoolExecutor  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

MAIN_DIR = Path(__file__).resolve().parents[2]
for _p in (str(MAIN_DIR / "src"), str(MAIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pipeline import assets, capacity, figures  # noqa: E402

CROSS_DB = assets.ASSET_DIR / "cross_figures.db"
WITHIN_THUMBS = assets.ASSET_DIR / "triage_thumbs"
CROSS_THUMBS = assets.ASSET_DIR / "cross_triage_thumbs"
LOCK_FILE = assets.ASSET_DIR / "cross_figures.lock"
WORK_DIR = assets.ASSET_DIR / "cross_work"
WORKERS = 6

SCHEME_RE = re.compile(r"\bscheme\b", re.I)
GA_RE = re.compile(r"ga\d|graphical|central illustration|\btoc\b|abstract", re.I)


def connect(db_path: Path = CROSS_DB) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(db_path), timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute(
        """CREATE TABLE IF NOT EXISTS archives (
            pack TEXT PRIMARY KEY,
            version TEXT,
            at REAL,
            papers INT,
            images INT,
            panels INT,
            indexed INT,
            thumbs INT,
            seconds REAL
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS panels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pid TEXT NOT NULL,
            pack TEXT NOT NULL,
            file TEXT NOT NULL,
            label TEXT NOT NULL,
            x INT, y INT, w INT, h INT,
            grain REAL,
            phash INT,
            dct64 BLOB NOT NULL,
            center_dct64 BLOB
        )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_panels_pid ON panels(pid)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_panels_pack ON panels(pack)")
    db.execute(
        """CREATE TABLE IF NOT EXISTS candidates (
            panel_a INT NOT NULL,
            panel_b INT NOT NULL,
            pid_a TEXT NOT NULL,
            pid_b TEXT NOT NULL,
            cosine REAL NOT NULL,
            symmetry TEXT NOT NULL,
            mode TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            at REAL,
            PRIMARY KEY (panel_a, panel_b)
        )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_cand_status ON candidates(status, cosine DESC)")
    db.execute(
        """CREATE TABLE IF NOT EXISTS verified (
            panel_a INT NOT NULL,
            panel_b INT NOT NULL,
            pid_a TEXT NOT NULL,
            pid_b TEXT NOT NULL,
            pack_a TEXT NOT NULL,
            pack_b TEXT NOT NULL,
            file_a TEXT NOT NULL,
            file_b TEXT NOT NULL,
            label_a TEXT NOT NULL,
            label_b TEXT NOT NULL,
            cosine REAL,
            ncc REAL NOT NULL,
            inliers INT,
            scale REAL,
            overlap REAL,
            turned REAL,
            mirrored INT,
            grain REAL,
            thumb TEXT,
            evidence_json TEXT,
            at REAL,
            PRIMARY KEY (panel_a, panel_b)
        )"""
    )
    db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return db


def _is_clean_within_match(label: str, ncc: float, ev: dict[str, Any]) -> bool:
    fa = (ev.get("a") or {}).get("file", "")
    fb = (ev.get("b") or {}).get("file", "")
    if SCHEME_RE.search(label or "") or GA_RE.search(f"{label} {fa} {fb}"):
        return False
    if ev.get("rule_out"):
        return False
    grain = float(ev.get("grain") or 0)
    overlap = float(ev.get("overlap") or 0)
    turned = abs(float(ev.get("turned") or 0)) > 3.0
    diff_fig = " and " in (label or "")
    one_panel = bool(ev.get("one_panel"))
    return grain >= 1.2 and overlap >= 0.20 and (turned or diff_fig or one_panel or ncc >= 0.97)


def _extract_one(folder_str: str) -> dict[str, Any]:
    from detectors import cross_figure_reuse as cfr

    d = Path(folder_str)
    try:
        idx_p = d / "index.json"
        if not idx_p.is_file():
            return {"pid": d.name, "rows": [], "stats": {"images": 0, "panels": 0, "indexed": 0, "errors": 1}}
        rows, stats = cfr.extract_folder(d, json.loads(idx_p.read_text(encoding="utf-8")))
        return {"pid": d.name, "rows": rows, "stats": stats}
    except Exception as exc:  # noqa: BLE001
        return {"pid": d.name, "rows": [], "stats": {"images": 0, "panels": 0, "indexed": 0, "errors": 1}, "error": str(exc)[:180]}


def _render_within_thumbs_for_archive(extracted_root: Path, pack_pids: set[str], fig_db: sqlite3.Connection) -> int:
    from detectors import cross_figure_reuse as cfr

    WITHIN_THUMBS.mkdir(parents=True, exist_ok=True)
    rendered = 0
    # Fetch all 'flag' matches for papers in this pack
    placeholders = ",".join("?" for _ in pack_pids)
    if not placeholders:
        return 0
    rows = fig_db.execute(
        f"SELECT pid, label, claim, ncc, evidence_json FROM matches WHERE status = 'flag' AND pid IN ({placeholders}) ORDER BY pid, ncc DESC",
        tuple(pack_pids),
    ).fetchall()
    per_pid: dict[str, list[tuple[str, str, float, dict[str, Any]]]] = defaultdict(list)
    for pid, label, claim, ncc, ev_s in rows:
        ev = json.loads(ev_s or "{}")
        if _is_clean_within_match(label or "", float(ncc or 0), ev):
            per_pid[pid].append((label or "", claim or "", float(ncc or 0), ev))

    for pid, matches in per_pid.items():
        folder = extracted_root / pid
        if not folder.is_dir():
            continue
        # Keep up to top 3 distinct matches per paper so disk stays tiny
        for idx, (label, claim, ncc, ev) in enumerate(matches[:3], 1):
            out_path = WITHIN_THUMBS / f"{pid}_{idx}.jpg"
            if out_path.is_file():
                continue
            a = ev.get("a") or {}
            b = ev.get("b") or {}
            pa = folder / str(a.get("file") or "")
            pb = folder / str(b.get("file") or "")
            if not pa.is_file() or not pb.is_file():
                continue
            turned = float(ev.get("turned") or 0)
            mir = " mirrored" if ev.get("mirrored") else ""
            rot = f" rot={turned:+.1f}deg" if abs(turned) > 1.0 else ""
            footer = f"{pid} | {label} | NCC={ncc:.3f} grain={ev.get('grain', 0)} ov={ev.get('overlap', 0)}{rot}{mir}"
            ok = cfr.render_comparison_thumb(
                pa, tuple(a["box"]), f"{pid} ({a.get('file', '')})",
                pb, tuple(b["box"]), f"{pid} ({b.get('file', '')})",
                footer, out_path, region_b=ev.get("region"),
            )
            if ok:
                rendered += 1
    return rendered


def _wait_if_paused(wait: bool, label: str) -> bool:
    """Return True if we should abort; when wait=True, sleep quietly until RIS_PAUSE_CHECK clears."""
    if not capacity.paused():
        return False
    if not wait:
        print(f"Paused by RIS_PAUSE_CHECK before {label}", flush=True)
        return True
    print(f"Yielding to RIS_PAUSE_CHECK before {label}; waiting until clear...", flush=True)
    while capacity.paused():
        time.sleep(60)
    print(f"Pause cleared; resuming {label}", flush=True)
    return False


def index_archives(max_archives: int = 999, wait_on_pause: bool = False) -> None:
    from detectors import cross_figure_reuse as cfr
    from detectors import figure_reuse as fr

    lock = LOCK_FILE.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another cross_figures run is in progress", flush=True)
        return

    db = connect()
    fig_db = figures.connect()
    listing = assets.connect()

    done_packs = {r[0] for r in db.execute("SELECT pack FROM archives WHERE version = ?", (cfr.VERSION,))}
    fig_done_pids = {r[0] for r in fig_db.execute("SELECT pid FROM papers WHERE version = ?", (fr.VERSION,))}
    all_packs = listing.execute("SELECT name, md5 FROM packs WHERE state='uploaded' ORDER BY name").fetchall()

    # Prioritize packs that ALSO still need within-paper figures.db (00165..00211) first!
    need_fig: list[tuple[str, str, set[str], set[str]]] = []
    index_only: list[tuple[str, str, set[str], set[str]]] = []
    for name, md5 in all_packs:
        pack_pids = {p for p, in listing.execute("SELECT pid FROM papers WHERE pack = ?", (name,))}
        missing_fig = pack_pids - fig_done_pids
        if name in done_packs and not missing_fig:
            continue
        if missing_fig:
            need_fig.append((name, md5, pack_pids, missing_fig))
        else:
            index_only.append((name, md5, pack_pids, set()))

    schedule = need_fig + index_only
    print(
        f"Planned {len(schedule)} archives ({len(need_fig)} need within-paper figures.db + cross index; "
        f"{len(index_only)} need cross index + triage thumbs)",
        flush=True,
    )

    processed = 0
    for name, md5, pack_pids, missing_fig in schedule:
        if processed >= max_archives:
            break
        if _wait_if_paused(wait_on_pause, name):
            break
        if not assets.disk_ok():
            print(f"Stopped: low disk floor reached before {name}", flush=True)
            break

        t0 = time.time()
        shutil.rmtree(WORK_DIR, ignore_errors=True)
        WORK_DIR.mkdir(parents=True)
        try:
            tar_path = WORK_DIR / f"{name}.tar"
            assets._rclone("copyto", f"{assets.REMOTE}/packs/{name}.tar", str(tar_path))
            if assets._md5(tar_path) != md5:
                raise RuntimeError(f"{name}: MD5 mismatch after download")
            extract_root = WORK_DIR / "x"
            with tarfile.open(tar_path) as tar:
                tar.extractall(extract_root, filter="data")
            tar_path.unlink()

            # 1. Finish within-paper figure_reuse if any papers in this pack are missing from figures.db
            if missing_fig:
                folders_fig = [d for d in sorted(extract_root.iterdir()) if d.is_dir() and d.name in missing_fig]
                if folders_fig:
                    print(f"{name} [within-paper figures]: ", end="", flush=True)
                    figures.check_folders(folders_fig, fig_db)
                    fig_done_pids.update(missing_fig)

            # 2. Render side-by-side visual triage thumbnails for clean within-paper flags in this pack
            n_thumbs = _render_within_thumbs_for_archive(extract_root, pack_pids, fig_db)

            # 3. Extract cross-paper photographic panel fingerprints (if pack not yet indexed)
            n_imgs = n_panels = n_indexed = 0
            if name not in done_packs:
                folders_all = [d for d in sorted(extract_root.iterdir()) if d.is_dir() and d.name in pack_pids]
                db.execute("DELETE FROM panels WHERE pack = ?", (name,))
                with ProcessPoolExecutor(capacity.workers(WORKERS)) as pool:
                    batch_rows: list[tuple[Any, ...]] = []
                    for res in pool.map(_extract_one, [str(f) for f in folders_all], chunksize=4):
                        st = res["stats"]
                        n_imgs += st.get("images", 0)
                        n_panels += st.get("panels", 0)
                        n_indexed += st.get("indexed", 0)
                        for row in res["rows"]:
                            batch_rows.append(
                                (
                                    res["pid"], name, row["file"], row["label"],
                                    row["x"], row["y"], row["w"], row["h"],
                                    row["grain"], row["phash"], row["dct64"], row["center_dct64"],
                                )
                            )
                db.executemany(
                    "INSERT INTO panels (pid, pack, file, label, x, y, w, h, grain, phash, dct64, center_dct64) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    batch_rows,
                )
                dt = time.time() - t0
                db.execute(
                    "INSERT OR REPLACE INTO archives VALUES (?,?,?,?,?,?,?,?,?)",
                    (name, cfr.VERSION, time.time(), len(folders_all), n_imgs, n_panels, n_indexed, n_thumbs, round(dt, 1)),
                )
                db.commit()
                done_packs.add(name)
                print(
                    f"{name}: indexed {n_indexed} photo panels ({n_imgs} imgs), rendered {n_thumbs} triage thumbs, {dt:.0f} s",
                    flush=True,
                )
            else:
                print(f"{name}: rendered {n_thumbs} triage thumbs (already indexed), {time.time() - t0:.0f} s", flush=True)
            processed += 1
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: ERROR {type(exc).__name__}: {exc}", flush=True)
        finally:
            shutil.rmtree(WORK_DIR, ignore_errors=True)


def search_candidates(threshold: float = 0.93, center_threshold: float = 0.95, max_cluster_papers: int = 15, wait_on_pause: bool = False) -> None:
    from detectors import cross_figure_reuse as cfr

    # Use multi-threaded BLAS for Stage 2 matrix multiply (respecting load / 6 threads max)
    t0 = time.time()
    db = connect()
    rows = db.execute("SELECT id, pid, dct64, center_dct64 FROM panels ORDER BY id").fetchall()
    if len(rows) < 2:
        print("Not enough indexed panels to search yet.", flush=True)
        return
    row_ids = [r[0] for r in rows]
    pids = [r[1] for r in rows]
    mat_full = cfr.dequantize_matrix([r[2] for r in rows])

    print(f"Stage 2 search: {len(rows):,} panels across {len(set(pids)):,} papers (threshold={threshold})", flush=True)

    last_log = [time.time()]

    def _prog(done: int, total: int, kept: int, tmpl: int) -> None:
        now = time.time()
        if now - last_log[0] >= 30 or done == total:
            print(f"  full-panel {done:,}/{total:,} ({100*done/total:.1f}%): {kept:,} pairs, {tmpl:,} templates skipped", flush=True)
            last_log[0] = now
        if _wait_if_paused(wait_on_pause, f"search chunk {done}/{total}"):
            raise SystemExit("Paused by RIS_PAUSE_CHECK during search")

    cands_full, st_full = cfr.find_candidates(
        mat_full, pids, row_ids, threshold=threshold, max_cluster_papers=max_cluster_papers,
        chunk_size=1024, mode="full", progress_cb=_prog,
    )
    print(f"Full-panel search done in {time.time() - t0:.1f} s: {st_full}", flush=True)

    # Center-crop search (catches bordered / cropped copies)
    t1 = time.time()
    ctr_rows = [(r[0], r[1], r[3]) for r in rows if r[3] and len(r[3]) == 64]
    cands_ctr: list[dict[str, Any]] = []
    if len(ctr_rows) >= 2:
        ctr_ids = [r[0] for r in ctr_rows]
        ctr_pids = [r[1] for r in ctr_rows]
        mat_ctr = cfr.dequantize_matrix([r[2] for r in ctr_rows])
        cands_ctr, st_ctr = cfr.find_candidates(
            mat_ctr, ctr_pids, ctr_ids, threshold=center_threshold, max_cluster_papers=max_cluster_papers,
            chunk_size=1024, mode="center", progress_cb=None,
        )
        print(f"Center-crop search done in {time.time() - t1:.1f} s: {st_ctr}", flush=True)

    # Merge (keep highest cosine per (panel_a, panel_b) pair)
    merged: dict[tuple[int, int], dict[str, Any]] = {}
    for c in (*cands_full, *cands_ctr):
        a, b = (c["panel_a"], c["panel_b"]) if c["panel_a"] < c["panel_b"] else (c["panel_b"], c["panel_a"])
        prev = merged.get((a, b))
        if prev is None or c["cosine"] > prev["cosine"]:
            merged[(a, b)] = {**c, "panel_a": a, "panel_b": b}

    now = time.time()
    existing_done = {
        (r[0], r[1])
        for r in db.execute("SELECT panel_a, panel_b FROM candidates WHERE status != 'pending'")
    }
    to_insert = [
        (c["panel_a"], c["panel_b"], c["pid_a"], c["pid_b"], c["cosine"], c["symmetry"], c["mode"], "pending", now)
        for key, c in merged.items()
        if key not in existing_done
    ]
    db.execute("DELETE FROM candidates WHERE status = 'pending'")
    db.executemany("INSERT OR REPLACE INTO candidates VALUES (?,?,?,?,?,?,?,?,?)", to_insert)
    db.execute("INSERT OR REPLACE INTO meta VALUES ('last_search_at', ?)", (str(now),))
    db.execute("INSERT OR REPLACE INTO meta VALUES ('last_search_stats', ?)", (json.dumps({"full": st_full, "merged": len(merged)}),))
    db.commit()
    print(f"Stored {len(to_insert):,} pending cross-paper candidate pairs (total merged={len(merged):,}).", flush=True)


def verify_candidates(max_pairs: int = 3000, wait_on_pause: bool = False) -> None:
    """Stage 3: extract only the needed images from Drive packs, run exact SIFT+RANSAC+NCC, render side-by-side cards."""
    from detectors import cross_figure_reuse as cfr

    db = connect()
    listing = assets.connect()
    pack_md5 = dict(listing.execute("SELECT name, md5 FROM packs WHERE state='uploaded'").fetchall())

    pending = db.execute(
        """SELECT c.panel_a, c.panel_b, c.cosine,
                  a.pid, a.pack, a.file, a.label, a.x, a.y, a.w, a.h,
                  b.pid, b.pack, b.file, b.label, b.x, b.y, b.w, b.h
           FROM candidates c
           JOIN panels a ON a.id = c.panel_a
           JOIN panels b ON b.id = c.panel_b
           WHERE c.status = 'pending'
           ORDER BY c.cosine DESC
           LIMIT ?""",
        (max_pairs,),
    ).fetchall()
    if not pending:
        print("No pending cross-paper candidates to verify.", flush=True)
        return

    # Collect minimal set of (pid, file) needed per Drive pack
    needed_by_pack: dict[str, set[str]] = defaultdict(set)
    for row in pending:
        needed_by_pack[row[4]].add(f"{row[3]}/{row[5]}")
        needed_by_pack[row[12]].add(f"{row[11]}/{row[13]}")

    print(
        f"Stage 3 verification: {len(pending):,} candidate pairs needing files from {len(needed_by_pack)} archives",
        flush=True,
    )

    # Extract only the needed image files into a compact local cache (< 1 GB), one Drive pack at a time
    cache_dir = WORK_DIR / "verify_imgs"
    shutil.rmtree(cache_dir, ignore_errors=True)
    cache_dir.mkdir(parents=True)
    CROSS_THUMBS.mkdir(parents=True, exist_ok=True)
    try:
        for pack_idx, (pack, members) in enumerate(sorted(needed_by_pack.items()), 1):
            if _wait_if_paused(wait_on_pause, f"verify pack {pack}"):
                return
            if not assets.disk_ok():
                print(f"Stopped: low disk floor during verify extraction at pack {pack}", flush=True)
                return
            tar_path = WORK_DIR / f"{pack}.tar"
            try:
                assets._rclone("copyto", f"{assets.REMOTE}/packs/{pack}.tar", str(tar_path))
                if pack in pack_md5 and assets._md5(tar_path) != pack_md5[pack]:
                    raise RuntimeError(f"{pack}: MD5 mismatch")
                with tarfile.open(tar_path) as tar:
                    for m in tar.getmembers():
                        if m.name in members and m.isfile():
                            out_f = cache_dir / m.name
                            out_f.parent.mkdir(parents=True, exist_ok=True)
                            src = tar.extractfile(m)
                            if src is not None:
                                out_f.write_bytes(src.read())
            finally:
                if tar_path.exists():
                    tar_path.unlink()
            if pack_idx % 20 == 0 or pack_idx == len(needed_by_pack):
                print(f"  extracted files from {pack_idx}/{len(needed_by_pack)} packs", flush=True)

        # Verify every pair via exact SIFT + RANSAC + fine-detail NCC
        n_verified = 0
        n_rejected = 0
        for row in pending:
            (pa_id, pb_id, cos, pid_a, pack_a, file_a, lbl_a, xa, ya, wa, ha,
             pid_b, pack_b, file_b, lbl_b, xb, yb, wb, hb) = row
            img_a = cache_dir / pid_a / file_a
            img_b = cache_dir / pid_b / file_b
            if not img_a.is_file() or not img_b.is_file():
                db.execute("UPDATE candidates SET status='missing_file' WHERE panel_a=? AND panel_b=?", (pa_id, pb_id))
                continue
            hit = cfr.verify_panel_pair(img_a, (xa, ya, wa, ha), img_b, (xb, yb, wb, hb))
            if not hit:
                db.execute("UPDATE candidates SET status='rejected' WHERE panel_a=? AND panel_b=?", (pa_id, pb_id))
                n_rejected += 1
                continue
            thumb_name = f"{pid_a}__{pid_b}__{pa_id}_{pb_id}.jpg"
            turned = float(hit.get("turned") or 0)
            mir = " mirrored" if hit.get("mirrored") else ""
            rot = f" rot={turned:+.1f}deg" if abs(turned) > 1.0 else ""
            footer = f"CROSS-PAPER | {pid_a} vs {pid_b} | NCC={hit['ncc']:.3f} inl={hit['inliers']} grain={hit['grain']}{rot}{mir}"
            cfr.render_comparison_thumb(
                img_a, (xa, ya, wa, ha), f"{pid_a} {lbl_a}",
                img_b, (xb, yb, wb, hb), f"{pid_b} {lbl_b}",
                footer, CROSS_THUMBS / thumb_name, region_b=hit.get("region"),
            )
            db.execute(
                "INSERT OR REPLACE INTO verified VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pa_id, pb_id, pid_a, pid_b, pack_a, pack_b, file_a, file_b, lbl_a, lbl_b,
                    cos, hit["ncc"], hit["inliers"], hit["scale"], hit["overlap"], hit["turned"],
                    int(bool(hit["mirrored"])), hit["grain"], thumb_name, json.dumps(hit), time.time(),
                ),
            )
            db.execute("UPDATE candidates SET status='verified' WHERE panel_a=? AND panel_b=?", (pa_id, pb_id))
            n_verified += 1
            if (n_verified + n_rejected) % 50 == 0:
                db.commit()
        db.commit()
        print(f"Stage 3 complete: {n_verified} VERIFIED cross-paper photo matches, {n_rejected} rejected.", flush=True)
    finally:
        shutil.rmtree(cache_dir, ignore_errors=True)


def status() -> None:
    db = connect()
    fig_db = figures.connect()
    listing = assets.connect()
    total_packs = listing.execute("SELECT COUNT(*) FROM packs WHERE state='uploaded'").fetchone()[0]
    within_papers = fig_db.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    within_flagged = fig_db.execute("SELECT COUNT(*) FROM papers WHERE flags > 0").fetchone()[0]
    indexed_packs = db.execute("SELECT COUNT(*) FROM archives").fetchone()[0]
    indexed_panels = db.execute("SELECT COUNT(*) FROM panels").fetchone()[0]
    cand_counts = dict(db.execute("SELECT status, COUNT(*) FROM candidates GROUP BY 1").fetchall())
    verified_pairs = db.execute("SELECT COUNT(*) FROM verified").fetchone()[0]
    verified_papers = db.execute(
        "SELECT COUNT(DISTINCT pid) FROM (SELECT pid_a AS pid FROM verified UNION SELECT pid_b AS pid FROM verified)"
    ).fetchone()[0]
    within_thumbs = len(list(WITHIN_THUMBS.glob("*.jpg"))) if WITHIN_THUMBS.is_dir() else 0
    cross_thumbs = len(list(CROSS_THUMBS.glob("*.jpg"))) if CROSS_THUMBS.is_dir() else 0
    print(
        json.dumps(
            {
                "uploaded_packs": total_packs,
                "within_paper_figures_checked": within_papers,
                "within_paper_figures_flagged": within_flagged,
                "within_triage_thumbs": within_thumbs,
                "cross_archives_indexed": indexed_packs,
                "cross_panels_indexed": indexed_panels,
                "cross_candidates": cand_counts,
                "cross_verified_pairs": verified_pairs,
                "cross_verified_papers": verified_papers,
                "cross_triage_thumbs": cross_thumbs,
            },
            indent=2,
        )
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_idx = sub.add_parser("index")
    p_idx.add_argument("--archives", type=int, default=999)
    p_idx.add_argument("--wait-on-pause", action="store_true")
    p_srch = sub.add_parser("search")
    p_srch.add_argument("--threshold", type=float, default=0.93)
    p_srch.add_argument("--center-threshold", type=float, default=0.95)
    p_srch.add_argument("--max-cluster", type=int, default=15)
    p_srch.add_argument("--wait-on-pause", action="store_true")
    p_ver = sub.add_parser("verify")
    p_ver.add_argument("--max-pairs", type=int, default=3000)
    p_ver.add_argument("--wait-on-pause", action="store_true")
    p_all = sub.add_parser("run-all")
    p_all.add_argument("--archives", type=int, default=999)
    p_all.add_argument("--threshold", type=float, default=0.93)
    p_all.add_argument("--max-pairs", type=int, default=3000)
    p_all.add_argument("--wait-on-pause", action="store_true")
    sub.add_parser("status")
    a = ap.parse_args()

    if a.cmd == "index":
        index_archives(a.archives, wait_on_pause=a.wait_on_pause)
    elif a.cmd == "search":
        search_candidates(a.threshold, a.center_threshold, a.max_cluster, wait_on_pause=a.wait_on_pause)
    elif a.cmd == "verify":
        verify_candidates(a.max_pairs, wait_on_pause=a.wait_on_pause)
    elif a.cmd == "run-all":
        index_archives(a.archives, wait_on_pause=a.wait_on_pause)
        if not _wait_if_paused(a.wait_on_pause, "Stage 2 search") and assets.disk_ok():
            search_candidates(a.threshold, wait_on_pause=a.wait_on_pause)
        if not _wait_if_paused(a.wait_on_pause, "Stage 3 verify") and assets.disk_ok():
            verify_candidates(a.max_pairs, wait_on_pause=a.wait_on_pause)
        # Refresh high-yield shortlist once within-paper figures.db has new data
        from pipeline import triage_shortlist
        triage_shortlist.write_outputs(triage_shortlist.build_shortlist())
    elif a.cmd == "status":
        status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
