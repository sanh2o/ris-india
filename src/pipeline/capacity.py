"""Bound development batches by spare CPU, memory and downstream storage."""
from pathlib import Path
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import threading
import time


_pause = {"at": float("-inf"), "on": False}
_pause_lock = threading.Lock()


def paused():
    """True while the machine's owner wants this job to step aside. RIS_PAUSE_CHECK is a command that exits 1 then;
    asked at most every 20 seconds. Unset, or failing in any other way, means carry on."""
    command = os.environ.get('RIS_PAUSE_CHECK')
    if not command:
        return False
    with _pause_lock:
        if time.monotonic() - _pause["at"] > 20:
            try:
                _pause["on"] = subprocess.run(shlex.split(command), stdout=subprocess.DEVNULL, timeout=15).returncode == 1
            except (OSError, subprocess.SubprocessError):
                _pause["on"] = False
            _pause["at"] = time.monotonic()
        return _pause["on"]


def room():
    try:
        available = next(int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines()
                         if line.startswith('MemAvailable:')) / 1024**2
        return os.getloadavg()[0], available
    except (OSError, AttributeError, StopIteration, ValueError):
        return float('inf'), 0


def workers(limit):
    load, memory = room()
    # Leave two logical threads for services. Under saturation, run a small low-priority pool.
    if memory < 16 or load == float('inf'):
        return min(2, limit)
    spare = max(2, int((os.cpu_count() or 2) - load) - 2)
    return min(limit, spare)


def archive_lag(main, assets):
    with sqlite3.connect(main.as_uri() + '?mode=ro', uri=True, timeout=5) as db:
        db.execute('ATTACH DATABASE ? AS archive', (assets.as_uri() + '?mode=ro',))
        # Include the partially filled pack, failed downloads and unconfirmed transfers.
        return db.execute("""SELECT count(*) FROM main.papers p
            LEFT JOIN archive.papers a ON a.pid=p.paper_id
            WHERE p.paper_id LIKE 'PMC%' AND p.state NOT LIKE 'NOT_SCREENED%'
              AND (a.state IS NULL OR a.state NOT IN ('uploaded','absent'))""").fetchone()[0]


def tranche(free_gib, lag, load, memory):
    if free_gib <= 50 or lag >= 8000 or memory < 6:
        return 0
    if free_gib < 60 or lag >= 4000:
        return 2000
    if free_gib >= 70 and lag < 1000 and load < 6 and memory >= 24:
        return 6000
    return 4000


if __name__ == '__main__':
    main = Path(__file__).resolve().parents[2] / 'data/interim/ris_pipeline.db'
    assets = Path(os.environ.get('RIS_ASSETS', Path.home() / 'risdata/assets')) / 'assets.db'
    try:
        lag = archive_lag(main, assets)
    except sqlite3.Error as exc:
        print('Cannot check archive, deferring new screening:', exc, file=sys.stderr)
        lag = 8000
    free = shutil.disk_usage(main.parent).free / 1024**3
    load, memory = room()
    print(f'Archive pending {lag}, free {free:.1f} GiB, load {load:.1f}, available {memory:.1f} GiB', file=sys.stderr)
    print(tranche(free, lag, load, memory))
