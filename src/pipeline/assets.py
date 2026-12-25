#!/usr/bin/env python3
"""Figures and data files of analysed papers, with a map of how each one relates to the text, archived on Google Drive.

For each paper, from NCBI's open-access dataset on AWS (the same source as the text), all from one version folder:
  * the article XML, so that the text and the files beside it always match;
  * every figure image and supplementary file it lists, checked against the MD5 the dataset gives;
  * index.json: each figure, table and supplementary file, its caption, its files, and the sentences that cite it,
    with the section they are in. Later checks start here ("the text says 40 %, the chart shows 60 %").
The paper's own PDF, video and audio are left out; so is any single file over MAX_FILE (the index records what was left out).

1,000 papers make one archive (an uncompressed tar: images are already compressed). Each is uploaded to
gdrive:ris-india-corpus/packs/ with rclone, its MD5 checked on Drive, then deleted here. Drive is fast with large files
and slow with many small ones, hence the archives. The indexes, and a list of what each archive holds, stay in
~/risdata/assets and also go to Drive. The order is: flagged papers, then the rest by priority.

Drive is cold storage, never a live backend: later passes download one archive, work on it here, delete it, and take
the next (see config/test_ladder.yaml). Every paper is checked with check_links() before it is packed; `verify` repeats
that on an archive downloaded back from Drive.

This is private working storage. Nothing here is published, and the paper licences (some non-commercial) allow that.

    python3 src/pipeline/assets.py run [--papers N] [--minutes M]   # fetch, pack, upload
    python3 src/pipeline/assets.py pilot --papers 30                 # measure only; nothing packed or uploaded
    python3 src/pipeline/assets.py verify ris-assets-00001             # download one archive and check every link
    python3 src/pipeline/assets.py status
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Optional

MAIN_DIR = Path(__file__).resolve().parents[2]
if str(MAIN_DIR / "src") not in sys.path:
    sys.path.insert(0, str(MAIN_DIR / "src"))

from pipeline import capacity  # noqa: E402
from pipeline.paper_text import BULK_URL, XLINK_HREF, _bulk_get, clean, node_text, split_sentences  # noqa: E402

ASSET_DIR = Path(os.environ.get("RIS_ASSETS", str(Path.home() / "risdata" / "assets")))
REMOTE = os.environ.get("RIS_ASSETS_REMOTE", "gdrive:ris-india-corpus")
BWLIMIT = os.environ.get("RIS_ASSETS_BWLIMIT", "10M")
PACK_SIZE = 1000
MAX_FILE = 50 * 1024 * 1024
DISK_FLOOR = 50 * 1024**3  # the server-wide floor
SKIP_EXT = {"mp4", "avi", "mov", "wmv", "mpg", "mpeg", "m4v", "flv", "webm", "mkv", "3gp", "mp3", "wav", "m4a", "ogg", "aac", "wma"}
IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "tif", "tiff", "bmp", "webp", "eps", "svg"}
SNIPPET = 600


# ---------------------------------------------------------------- what the text says about each file

def _parents(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {c: p for p in root.iter() for c in p}


def _section(el: ET.Element, up: dict[ET.Element, ET.Element]) -> str:
    titles = []
    while el in up:
        el = up[el]
        if el.tag == "sec":
            t = node_text(el.find("title"))
            if t:
                titles.append(t)
        elif el.tag in ("abstract", "trans-abstract"):
            titles.append("Abstract")
    return " › ".join(reversed(titles))


def _cited(p: ET.Element) -> list[tuple[list[str], int]]:
    """(target ids, character offset in the paragraph's plain text) for each figure/table/supplement citation."""
    out: list[tuple[list[str], int]] = []
    pos = 0

    def walk(n: ET.Element) -> None:
        nonlocal pos
        if n.tag == "xref" and n.get("ref-type") in ("fig", "table", "supplementary-material", "table-wrap"):
            out.append(((n.get("rid") or "").split(), pos))
        pos += len(n.text or "")
        for c in n:
            if c.tag in ("fig", "table-wrap", "supplementary-material", "disp-formula"):
                pos += len(c.tail or "")
                continue
            walk(c)
            pos += len(c.tail or "")

    walk(p)
    return out


def _raw_text(p: ET.Element) -> str:
    """Plain text with the same offsets _cited counts (floats inside the paragraph left out)."""
    parts: list[str] = []

    def walk(n: ET.Element) -> None:
        parts.append(n.text or "")
        for c in n:
            if c.tag not in ("fig", "table-wrap", "supplementary-material", "disp-formula"):
                walk(c)
            parts.append(c.tail or "")

    walk(p)
    return "".join(parts)


def _sentence(text: str, at: int) -> str:
    for a, b in split_sentences(text):
        if a <= at < b or (b == len(text) and at >= a):
            return clean(text[a:b])[:SNIPPET]
    return clean(text)[:SNIPPET]


def link_map(art: ET.Element) -> dict[str, Any]:
    """Figures, tables and supplementary material, with captions, file names, and the sentences citing each."""
    up = _parents(art)
    items: dict[str, dict[str, Any]] = {}
    kinds = {"fig": "figure", "table-wrap": "table", "supplementary-material": "supplement"}
    for tag, kind in kinds.items():
        for el in art.iter(tag):
            iid = el.get("id") or f"{kind}-{len(items) + 1}"
            files = [g.get(XLINK_HREF) for g in el.iter() if g.tag in ("graphic", "media", "inline-graphic") and g.get(XLINK_HREF)]
            if tag == "supplementary-material" and el.get(XLINK_HREF):
                files.append(el.get(XLINK_HREF))
            items[iid] = {
                "id": iid, "kind": kind, "label": node_text(el.find("label")),
                "caption": node_text(el.find("caption"))[:2000],
                "section": _section(el, up),
                "files": list(dict.fromkeys(files)), "cited_in": [],
            }
    for p in art.iter("p"):
        cites = _cited(p)
        if not cites:
            continue
        text = _raw_text(p)
        where = _section(p, up)
        for rids, at in cites:
            for rid in rids:
                if rid in items and len(items[rid]["cited_in"]) < 20:
                    s = _sentence(text, at)
                    if not any(c["sentence"] == s for c in items[rid]["cited_in"]):
                        items[rid]["cited_in"].append({"section": where, "sentence": s})
    return {"items": list(items.values())}


# ---------------------------------------------------------------- files of one paper

def _stem(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0].lower() if "." in base else base.lower()


def choose(meta: dict[str, Any], sizes: dict[str, int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(files to keep, files left out with the reason). The paper's own XML/PDF/TXT/JSON are never media_urls."""
    keep, skip = [], []
    for url in meta.get("media_urls") or []:
        m = re.match(r"s3://pmc-oa-opendata/([^?]+)(?:\?md5=([0-9a-f]{32}))?", url)
        if not m:
            continue
        key, md5 = m.group(1), m.group(2) or ""
        name = key.split("/", 1)[1]
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        size = sizes.get(key, 0)
        row = {"name": name, "key": key, "md5": md5, "bytes": size}
        if ext in SKIP_EXT:
            skip.append({**row, "why": "video or audio"})
        elif size > MAX_FILE:
            skip.append({**row, "why": f"over {MAX_FILE // 2**20} MB"})
        else:
            keep.append(row)
    return keep, skip


def _listing(pid: str) -> tuple[str, dict[str, int]]:
    """Latest version folder and the size of every file in it."""
    r = _bulk_get(BULK_URL, params={"list-type": 2, "prefix": f"{pid}."})
    if r.status_code != 200:
        raise RuntimeError(f"listing HTTP {r.status_code}")
    sizes = {k: int(s) for k, s in re.findall(r"<Key>([^<]+)</Key>.*?<Size>(\d+)</Size>", r.text)}
    versions = sorted({int(m.group(1)) for k in sizes if (m := re.match(rf"{pid}\.(\d+)/", k))})
    if not versions:
        return "", {}
    name = f"{pid}.{versions[-1]}"
    return name, {k: v for k, v in sizes.items() if k.startswith(name + "/")}


def _get_checked(key: str, md5: str) -> tuple[bytes, str, str]:
    """(content, its MD5, the listed MD5 if that was stale). Now and then the dataset's list carries a stale MD5;
    the transfer is still sound if AWS's own checksum (the ETag) agrees."""
    got = _bulk_get(f"{BULK_URL}{key}")
    if got.status_code != 200:
        raise RuntimeError(f"{key}: HTTP {got.status_code}")
    h = hashlib.md5(got.content).hexdigest()
    if md5 and h != md5:
        if h != (got.headers.get("ETag") or "").strip('"'):
            raise RuntimeError(f"{key}: MD5 differs")
        return got.content, h, md5
    return got.content, h, ""


def fetch_paper(pid: str, dest: Path) -> dict[str, Any]:
    """Download one paper into dest/: the article XML, figures and data files, all of one version, and index.json.

    The XML is taken from the same version folder as the files, so the links in index.json always match the files
    beside them, even if the text cached for the first pass came from an earlier version."""
    name, sizes = _listing(pid)
    if not name:
        return {"pid": pid, "state": "absent"}
    r = _bulk_get(f"{BULK_URL}{name}/{name}.json")
    if r.status_code != 200:
        raise RuntimeError(f"metadata HTTP {r.status_code}")
    meta = r.json()
    keep, skip = choose(meta, sizes)
    tmp = dest.with_name(dest.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    xml_md5 = (re.search(r"md5=([0-9a-f]{32})", meta.get("xml_url") or "") or [None, ""])[1]
    raw, h, _ = _get_checked(f"{name}/{name}.xml", xml_md5)
    article = {"name": f"{name}.xml", "bytes": len(raw), "md5": h}
    (tmp / article["name"]).write_bytes(raw)
    root = ET.fromstring(raw)
    art = root if root.tag == "article" else next(root.iter("article"), None)
    for f in keep:
        content, h, stale = _get_checked(f["key"], f["md5"])
        if stale:
            f["listed_md5"] = stale
        f["md5"], f["bytes"] = h, len(content)
        (tmp / f["name"]).write_bytes(content)
    links = link_map(art) if art is not None else {"items": []}
    named = {_stem(x) for it in links["items"] for x in it["files"]}
    have = {_stem(f["name"]): f["name"] for f in keep}
    left_out = {_stem(f["name"]) for f in skip}
    for it in links["items"]:  # file names in the text often lack the extension
        it["files"] = [have.get(_stem(x), x) for x in it["files"]]
        it["missing"] = [x for x in it["files"] if _stem(x) not in have and _stem(x) not in left_out]
    index = {
        "schema": 2, "pid": pid, "version": name, "article": article,
        "doi": meta.get("doi") or "", "license": meta.get("license_code") or "", "retracted": bool(meta.get("is_retracted")),
        "files": [{k: f[k] for k in ("name", "bytes", "md5", "listed_md5") if k in f} | {"type": "image" if f["name"].rsplit(".", 1)[-1].lower() in IMAGE_EXT else "data"} for f in keep],
        "not_kept": [{k: f[k] for k in ("name", "bytes", "why")} for f in skip],
        "not_in_text": [f["name"] for f in keep if _stem(f["name"]) not in named],
        **links,
    }
    (tmp / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(dest, ignore_errors=True)
    tmp.replace(dest)
    return {"pid": pid, "state": "staged", "version": name, "n_files": len(keep), "bytes": sum(f["bytes"] for f in keep) + len(raw),
            "skipped": len(skip), "images": sum(1 for f in index["files"] if f["type"] == "image")}


def check_links(folder: Path, deep: bool = True) -> list[str]:
    """Problems with one paper's folder: a listed file absent, the wrong size or (deep) the wrong MD5; a file not
    listed; a figure, table or supplement pointing at a file that is neither here nor recorded as left out or missing.
    An empty list means every link resolves."""
    try:
        index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"index.json unreadable: {exc}"]
    problems = []
    listed = [index.get("article") or {}] + index.get("files", [])
    for f in listed:
        p = folder / str(f.get("name", ""))
        if not f.get("name") or not p.is_file():
            problems.append(f"listed but absent: {f.get('name')}")
        elif p.stat().st_size != f.get("bytes"):
            problems.append(f"size differs: {f['name']}")
        elif deep and _md5(p) != f.get("md5"):
            problems.append(f"MD5 differs: {f['name']}")
    present = {p.name for p in folder.iterdir()} - {"index.json"}
    problems += [f"not listed: {n}" for n in sorted(present - {str(f.get("name")) for f in listed})]
    names = {_stem(f["name"]) for f in index.get("files", [])} | {_stem(f["name"]) for f in index.get("not_kept", [])}
    for it in index.get("items", []):
        for x in it.get("files", []):
            if _stem(x) not in names and x not in it.get("missing", []):
                problems.append(f"broken link: {it.get('id')} -> {x}")
    if index.get("schema", 1) < 2:
        problems.append("old index without the article XML")
    return problems


# ---------------------------------------------------------------- bookkeeping

def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    path = path or ASSET_DIR / "assets.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS papers (pid TEXT PRIMARY KEY, state TEXT, version TEXT, n_files INT, bytes INT,
            images INT, skipped INT, pack TEXT, detail TEXT, updated REAL);
        CREATE TABLE IF NOT EXISTS packs (name TEXT PRIMARY KEY, n_papers INT, bytes INT, md5 TEXT, state TEXT, updated REAL);
    """)
    return db


def _save(db: sqlite3.Connection, row: dict[str, Any]) -> None:
    db.execute("INSERT OR REPLACE INTO papers (pid, state, version, n_files, bytes, images, skipped, pack, detail, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
               (row["pid"], row["state"], row.get("version"), row.get("n_files"), row.get("bytes"), row.get("images"),
                row.get("skipped"), row.get("pack"), row.get("detail"), time.time()))


def wanted(limit: int) -> list[str]:
    """Analysed PMC papers not yet archived: flagged first, then by priority."""
    from pipeline import priority
    from pipeline.tracker_db import DEFAULT_DB_PATH
    main = sqlite3.connect(f"file:{DEFAULT_DB_PATH}?mode=ro", uri=True)
    rows = main.execute("SELECT paper_id, state FROM papers WHERE paper_id LIKE 'PMC%' AND state NOT LIKE 'NOT_SCREENED%'").fetchall()
    done = {r[0] for r in connect().execute("SELECT pid FROM papers WHERE state IN ('staged','packed','uploaded','absent')")}
    score = priority.load()
    todo = [(0 if s.startswith(("AGENT_TRIAGED", "CANDIDATE")) else 1, -score.get(p, 0), p) for p, s in rows if p not in done]
    return [p for *_, p in sorted(todo)[:limit]]


# ---------------------------------------------------------------- archives

def _md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_pack(db: sqlite3.Connection, pids: list[str]) -> Optional[Path]:
    """Pack staged papers whose links all resolve. A paper that fails is dropped from staging and fetched again later."""
    good = []
    for pid in pids:
        problems = check_links(ASSET_DIR / "staging" / pid)
        if problems:
            _save(db, {"pid": pid, "state": "error", "detail": "links: " + "; ".join(problems[:3])[:300]})
            shutil.rmtree(ASSET_DIR / "staging" / pid, ignore_errors=True)
        else:
            good.append(pid)
    db.commit()
    if not good:
        return None
    pids = good
    n = db.execute("SELECT COUNT(*) FROM packs").fetchone()[0] + 1
    name = f"ris-assets-{n:05d}"
    out = ASSET_DIR / "packs"
    out.mkdir(parents=True, exist_ok=True)
    tar_path = out / f"{name}.tar"
    manifest = {}
    with tarfile.open(tar_path.with_suffix(".tar.part"), "w") as tar:
        for pid in pids:
            d = ASSET_DIR / "staging" / pid
            tar.add(d, arcname=pid)
            index = json.loads((d / "index.json").read_text(encoding="utf-8"))
            manifest[pid] = {"version": index["version"], "files": [f["name"] for f in index["files"]]}
            keep = ASSET_DIR / "index" / f"{pid}.json.gz"
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_bytes(gzip.compress(json.dumps(index, ensure_ascii=False).encode()))
    tar_path.with_suffix(".tar.part").replace(tar_path)
    (out / f"{name}.manifest.json.gz").write_bytes(gzip.compress(json.dumps(manifest).encode()))
    db.execute("INSERT INTO packs VALUES (?,?,?,?,?,?)", (name, len(pids), tar_path.stat().st_size, _md5(tar_path), "built", time.time()))
    db.executemany("UPDATE papers SET state='packed', pack=? WHERE pid=?", [(name, p) for p in pids])
    db.commit()
    for pid in pids:
        shutil.rmtree(ASSET_DIR / "staging" / pid, ignore_errors=True)
    return tar_path


def _rclone_bin() -> str:
    """cron's PATH leaves out ~/.local/bin, where rclone is installed here."""
    return shutil.which("rclone") or str(Path.home() / ".local" / "bin" / "rclone")


def _rclone(*args: str, timeout: int = 6 * 3600) -> str:
    r = subprocess.run([_rclone_bin(), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"rclone {args[0]} failed: {r.stderr.strip()[-300:]}")
    return r.stdout


def remote_md5(remote_file: str) -> str:
    rows = json.loads(_rclone("lsjson", "--hash", remote_file, timeout=300) or "[]")
    return ((rows[0].get("Hashes") or {}).get("md5") or "").lower() if rows else ""


def upload(db: sqlite3.Connection, remote: str = REMOTE) -> int:
    """Upload every built archive, check its MD5 on the far side, then delete it here."""
    done = 0
    for name, md5 in db.execute("SELECT name, md5 FROM packs WHERE state='built' ORDER BY name").fetchall():
        tar_path = ASSET_DIR / "packs" / f"{name}.tar"
        man = tar_path.with_name(f"{name}.manifest.json.gz")
        _rclone("copyto", str(tar_path), f"{remote}/packs/{name}.tar", "--bwlimit", BWLIMIT, "--drive-chunk-size", "64M",
                "--log-file", str(ASSET_DIR / "rclone.log"), "--log-level", "INFO", "--stats", "5m")
        _rclone("copyto", str(man), f"{remote}/packs/{name}.manifest.json.gz")
        if remote_md5(f"{remote}/packs/{name}.tar") != md5:
            raise RuntimeError(f"{name}: MD5 on the remote differs; kept here")
        db.execute("UPDATE packs SET state='uploaded', updated=? WHERE name=?", (time.time(), name))
        db.execute("UPDATE papers SET state='uploaded' WHERE pack=?", (name,))
        db.commit()
        tar_path.unlink()
        done += 1
        print(f"uploaded {name} ({md5})", flush=True)
    return done


# ---------------------------------------------------------------- runs

def verify(name: str, remote: str = REMOTE) -> dict[str, Any]:
    """Download one archive from Drive, as any later pass would, and check every paper's links inside it."""
    work = ASSET_DIR / "verify"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        _rclone("copyto", f"{remote}/packs/{name}.tar", str(work / f"{name}.tar"))
        _rclone("copyto", f"{remote}/packs/{name}.manifest.json.gz", str(work / "manifest.json.gz"))
        manifest = json.loads(gzip.decompress((work / "manifest.json.gz").read_bytes()))
        listed = connect().execute("SELECT md5 FROM packs WHERE name=?", (name,)).fetchone()
        out: dict[str, Any] = {"archive": name, "md5_as_recorded": bool(listed) and _md5(work / f"{name}.tar") == listed[0],
                               "papers": 0, "files": 0, "items": 0, "links": 0, "problems": {}}
        with tarfile.open(work / f"{name}.tar") as tar:
            tar.extractall(work / "x", filter="data")
        for d in sorted((work / "x").iterdir()):
            problems = check_links(d)
            if d.name not in manifest:
                problems.append("not in the manifest")
            if problems:
                out["problems"][d.name] = problems[:5]
            index = json.loads((d / "index.json").read_text(encoding="utf-8")) if (d / "index.json").is_file() else {}
            out["papers"] += 1
            out["files"] += len(index.get("files", []))
            out["items"] += len(index.get("items", []))
            out["links"] += sum(len(it.get("files", [])) for it in index.get("items", []))
        out["missing_from_archive"] = sorted(set(manifest) - {d.name for d in (work / "x").iterdir()})
        kinds: dict[str, int] = {}
        for v in out["problems"].values():
            for prob in v:
                k = prob.split(":")[0]
                kinds[k] = kinds.get(k, 0) + 1
        print(json.dumps({**{k: v for k, v in out.items() if k != "problems"}, "papers_with_problems": len(out["problems"]),
                          "problem_kinds": kinds, "examples": dict(list(out["problems"].items())[:3])}, indent=1), flush=True)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def disk_ok() -> bool:
    return shutil.disk_usage(ASSET_DIR if ASSET_DIR.exists() else Path.home()).free > DISK_FLOOR


def fetch_many(pids: list[str], db: sqlite3.Connection, workers: int = 12, deadline: float = float("inf")) -> list[dict[str, Any]]:
    stage = ASSET_DIR / "staging"
    stage.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []

    def one(pid: str) -> dict[str, Any]:
        if time.time() > deadline or not disk_ok() or capacity.paused():
            return {"pid": pid, "state": "later"}
        try:
            return fetch_paper(pid, stage / pid)
        except Exception as exc:  # noqa: BLE001 - one paper's failure must not stop the rest
            shutil.rmtree(stage / f"{pid}.part", ignore_errors=True)
            return {"pid": pid, "state": "error", "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}

    with ThreadPoolExecutor(workers) as pool:
        for row in pool.map(one, pids):
            if row["state"] != "later":
                _save(db, row)
                rows.append(row)
                if len(rows) % 200 == 0:
                    db.commit()
    db.commit()
    return rows


def run(papers: int, minutes: float, remote: str = REMOTE, upload_too: bool = True, flush: bool = False) -> None:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    lock = (ASSET_DIR / "run.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another archive run is in progress", flush=True)
        return
    db = connect()
    deadline = time.time() + minutes * 60
    if upload_too:
        upload(db, remote)  # anything left over from an interrupted run
    left = papers
    while left > 0 and time.time() < deadline and disk_ok() and not capacity.paused():
        pids = wanted(min(left, PACK_SIZE))
        if not pids:
            break
        t = time.time()
        rows = fetch_many(pids, db, deadline=deadline)
        left -= len(rows)
        got = [r for r in rows if r["state"] == "staged"]
        print(f"{len(got)} papers fetched, {sum(r['n_files'] for r in got)} files, {sum(r['bytes'] for r in got) / 1e9:.2f} GB, "
              f"{sum(r['state'] == 'error' for r in rows)} errors, {time.time() - t:.0f} s", flush=True)
        _pass2()
        _pack_ready(db, flush=False)
        if upload_too:
            upload(db, remote)
        if not rows:
            break
    if flush:
        _pass2()
    _pack_ready(db, flush=flush)
    if upload_too:
        upload(db, remote)
    status()


def _pass2() -> None:
    """Pass-2 checks on the staged folders while they are still here, which saves a Drive round trip later."""
    try:
        from pipeline import pass2
        pass2.staged()
    except Exception as exc:  # noqa: BLE001 - archiving must go on; pass2.py catch-up covers these papers later
        print(f"pass 2 on staged folders failed: {type(exc).__name__}: {exc}", flush=True)


def _pack_ready(db: sqlite3.Connection, flush: bool) -> None:
    staged = [r[0] for r in db.execute("SELECT pid FROM papers WHERE state='staged' ORDER BY updated")]
    staged = [p for p in staged if (ASSET_DIR / "staging" / p / "index.json").is_file()]
    while len(staged) >= PACK_SIZE or (flush and staged):
        build_pack(db, staged[:PACK_SIZE])
        staged = [r[0] for r in db.execute("SELECT pid FROM papers WHERE state='staged' ORDER BY updated")]
        staged = [p for p in staged if (ASSET_DIR / "staging" / p / "index.json").is_file()]


def status() -> dict[str, Any]:
    db = connect()
    by = dict(db.execute("SELECT state, COUNT(*) FROM papers GROUP BY state").fetchall())
    files, size, images = db.execute("SELECT COALESCE(SUM(n_files),0), COALESCE(SUM(bytes),0), COALESCE(SUM(images),0) FROM papers").fetchone()
    packs = dict(db.execute("SELECT state, COUNT(*) FROM packs GROUP BY state").fetchall())
    out = {"papers": by, "files": files, "images": images, "gb": round(size / 1e9, 2), "packs": packs}
    print(json.dumps(out), flush=True)
    return out


def pilot(papers: int) -> None:
    """Fetch a few papers into a scratch folder and report sizes and timing; nothing is packed, uploaded or recorded."""
    global ASSET_DIR
    ASSET_DIR = ASSET_DIR / "pilot"
    shutil.rmtree(ASSET_DIR, ignore_errors=True)
    db = connect()
    pids = wanted(papers)
    t = time.time()
    rows = fetch_many(pids, db)
    took = time.time() - t
    ok = [r for r in rows if r["state"] == "staged"]
    linked = cited = items = 0
    for r in ok:
        idx = json.loads((ASSET_DIR / "staging" / r["pid"] / "index.json").read_text(encoding="utf-8"))
        items += len(idx["items"])
        cited += sum(1 for it in idx["items"] if it["cited_in"])
        linked += sum(1 for f in idx["files"] if f["name"] not in idx["not_in_text"])
    n_files = sum(r["n_files"] for r in ok)
    print(json.dumps({
        "papers": len(rows), "fetched": len(ok), "errors": [r for r in rows if r["state"] == "error"][:5],
        "absent": sum(r["state"] == "absent" for r in rows), "seconds": round(took, 1),
        "files": n_files, "images": sum(r["images"] for r in ok), "skipped": sum(r["skipped"] for r in ok),
        "mb_per_paper": round(sum(r["bytes"] for r in ok) / max(len(ok), 1) / 1e6, 3),
        "files_matched_to_text": f"{linked}/{n_files}", "items_cited_in_text": f"{cited}/{items}",
    }, indent=1))


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--papers", type=int, default=20000)
    r.add_argument("--minutes", type=float, default=150)
    r.add_argument("--no-upload", action="store_true")
    r.add_argument("--flush", action="store_true", help="also pack a last, smaller archive")
    p = sub.add_parser("pilot")
    p.add_argument("--papers", type=int, default=30)
    v = sub.add_parser("verify", help="download one archive from Drive and check every link in it")
    v.add_argument("name", help="e.g. ris-assets-00001")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        run(a.papers, a.minutes, upload_too=not a.no_upload, flush=a.flush)
    elif a.cmd == "verify":
        return 0 if not verify(a.name)["problems"] else 1
    elif a.cmd == "pilot":
        pilot(a.papers)
    else:
        status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
