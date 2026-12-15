"""Pass 2: the random-number match on a paper's supplementary data files, not just the tables printed in the article.

Reads the files in one archived paper folder (src/pipeline/assets.py): Excel .xlsx sheets, Word .docx tables, CSV/TSV and
plain text, PDF supplements (through `pdftotext -layout`, which keeps columns lined up), and the same inside .zip files.
Every run of at least 8 numbers down a column is tested with seeded_random.match(): does it equal, in order and after any
scaling and shifting, one of the stored sequences from R, Python, NumPy or MATLAB for about 10,000 common seeds?

Spreadsheets keep full precision, which makes a match far stronger evidence than a printed table, but the stored
sequences are float32, so values are rounded to 6 significant figures first. Papers whose text or file says the data are
simulated are left out, as in pass 1. Old binary formats (.xls, .doc, .ppt) and anything else are listed as unread.

Open-source tools only (Python standard library, numpy, poppler's pdftotext); runs on this machine; no paid service.
"""
from __future__ import annotations

import csv
import io
import math
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterator, Optional

from detectors import seeded_random
from detectors.common import Finding, normalise

NAME, VERSION, TIER = "seeded_random_files", "0.1.0", "T1"
READ = {"xlsx", "xlsm", "docx", "csv", "tsv", "txt", "dat", "tab", "pdf", "zip"}
MAX_ROWS, MAX_COLS = 5000, 300      # per sheet or table; beyond this the rest is not read
MAX_RUNS_FILE, MAX_RUNS_PAPER = 400, 2000
MAX_PDF_PAGES, PDF_TIMEOUT = 80, 60
MAX_ZIP_MEMBER, MAX_ZIP_TOTAL = 50 * 2**20, 300 * 2**20
SIG = 6                             # significant figures kept from full-precision values
_NUM = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


# ---------------------------------------------------------------- readers: each yields (where, rows of cell strings)

def _col(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def read_xlsx(data: bytes) -> Iterator[tuple[str, list[list[str]]]]:
    z = zipfile.ZipFile(io.BytesIO(data))
    names = set(z.namelist())
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{_S}si"):
            shared.append("".join(t.text or "" for t in si.iter(f"{_S}t")))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
            rels[r.get("Id")] = r.get("Target", "").lstrip("/")
    sheets = []
    if "xl/workbook.xml" in names:
        for s in ET.fromstring(z.read("xl/workbook.xml")).iter(f"{_S}sheet"):
            target = rels.get(s.get(f"{_R}id"), "")
            path = target if target.startswith("xl/") else f"xl/{target}"
            if path in names:
                sheets.append((s.get("name") or path, path))
    for title, path in sheets:
        grid: dict[int, dict[int, str]] = {}
        with z.open(path) as f:
            for _, el in ET.iterparse(f):
                if el.tag != f"{_S}c":
                    continue
                ref, t = el.get("r") or "", el.get("t")
                row = int(re.sub(r"\D", "", ref) or 0) - 1
                col = _col(ref)
                if 0 <= row < MAX_ROWS and 0 <= col < MAX_COLS:
                    v = el.find(f"{_S}v")
                    if t == "s" and v is not None and (v.text or "").isdigit() and int(v.text) < len(shared):
                        val = shared[int(v.text)]
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in el.iter(f"{_S}t"))
                    else:
                        val = v.text if v is not None and v.text else ""
                    grid.setdefault(row, {})[col] = val
                el.clear()
        if grid:
            width = max(max(r) for r in grid.values()) + 1
            yield f"sheet {title}", [[grid.get(i, {}).get(j, "") for j in range(width)] for i in range(max(grid) + 1)]


def read_docx(data: bytes) -> Iterator[tuple[str, list[list[str]]]]:
    z = zipfile.ZipFile(io.BytesIO(data))
    if "word/document.xml" not in z.namelist():
        return
    root = ET.fromstring(z.read("word/document.xml"))
    for k, tbl in enumerate(root.iter(f"{_W}tbl"), 1):
        rows = [["".join(t.text or "" for t in tc.iter(f"{_W}t")) for tc in tr.findall(f"{_W}tc")] for tr in tbl.findall(f"{_W}tr")]
        if rows:
            yield f"table {k}", rows[:MAX_ROWS]


def read_delimited(data: bytes) -> Iterator[tuple[str, list[list[str]]]]:
    text = data[:20 * 2**20].decode("utf-8", errors="replace")
    lines = text.splitlines()[:MAX_ROWS]
    sample = "\n".join(lines[:50])
    delim = max(("\t", ",", ";", "|"), key=sample.count)
    if sample.count(delim) >= len(lines[:50]):
        rows = list(csv.reader(lines, delimiter=delim))
    else:
        rows = [ln.split() for ln in lines]
    yield "file", rows


def read_pdf(path: Path) -> Iterator[tuple[str, list[list[str]]]]:
    """Text laid out as on the page; a run of lines with the same number of cells (split on 2+ spaces) is a table."""
    tool = shutil.which("pdftotext")
    if not tool:
        raise RuntimeError("pdftotext is not installed")
    r = subprocess.run([tool, "-layout", "-l", str(MAX_PDF_PAGES), str(path), "-"], capture_output=True, timeout=PDF_TIMEOUT)
    pages = r.stdout.decode("utf-8", errors="replace").split("\f")
    for p, page in enumerate(pages, 1):
        block: list[list[str]] = []
        for line in page.splitlines() + [""]:
            cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
            if cells and (not block or len(cells) == len(block[-1])):
                block.append(cells)
                continue
            if len(block) >= seeded_random.MIN_N:
                yield f"page {p}", block
            block = [cells] if cells else []


def _tables(name: str, data: bytes, path: Optional[Path], depth: int = 0) -> Iterator[tuple[str, list[list[str]]]]:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in ("xlsx", "xlsm"):
        yield from read_xlsx(data)
    elif ext == "docx":
        yield from read_docx(data)
    elif ext in ("csv", "tsv", "txt", "dat", "tab"):
        yield from read_delimited(data)
    elif ext == "pdf":
        if path is None:
            raise RuntimeError("PDF inside an archive")  # handled by the zip reader, which writes it out first
        yield from read_pdf(path)
    elif ext == "zip" and depth == 0:
        yield from _zip(data, path)
    else:
        raise ValueError("unread format")


def _zip(data: bytes, path: Optional[Path]) -> Iterator[tuple[str, list[list[str]]]]:
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            ext = info.filename.rsplit(".", 1)[-1].lower() if "." in info.filename else ""
            if info.is_dir() or ext not in READ - {"zip"} or info.file_size > MAX_ZIP_MEMBER or total + info.file_size > MAX_ZIP_TOTAL:
                continue
            total += info.file_size
            inner = z.read(info)
            tmp = None
            if ext == "pdf" and path is not None:
                tmp = path.with_name(f".zip-member-{abs(hash(info.filename))}.pdf")
                tmp.write_bytes(inner)
            try:
                for where, rows in _tables(info.filename, inner, tmp, depth=1):
                    yield f"{info.filename}, {where}", rows
            except (ValueError, RuntimeError, zipfile.BadZipFile, ET.ParseError, subprocess.TimeoutExpired):
                continue
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- columns

def _clean(cell: str) -> str:
    c = normalise(str(cell)).replace(",", "") if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", normalise(str(cell))) else normalise(str(cell))
    return c


def _rounded(values: list[str]) -> list[str]:
    """Full-precision values (spreadsheets) rounded to SIG significant figures, all with the same number of decimals."""
    if max(len(v.partition(".")[2]) for v in values) <= SIG and not any("e" in v.lower() for v in values):
        return values
    x = [float(v) for v in values]
    top = max(abs(v) for v in x) or 1.0
    d = max(0, SIG - 1 - math.floor(math.log10(top)))
    return [f"{v:.{d}f}" for v in x]


def runs(rows: list[list[str]]) -> list[tuple[int, int, list[str], int]]:
    """(column, first row, values, number of numeric runs beside it) for each run of numbers down a column."""
    width = min(max((len(r) for r in rows), default=0), MAX_COLS)
    found = []
    for j in range(width):
        i = 0
        while i < len(rows):
            if j < len(rows[i]) and _NUM.match(_clean(rows[i][j])):
                start = i
                vals = []
                while i < len(rows) and j < len(rows[i]) and _NUM.match(c := _clean(rows[i][j])):
                    vals.append(c)
                    i += 1
                vals = vals[:seeded_random.LENGTH]
                if len(vals) >= seeded_random.MIN_N:
                    x = [float(v) for v in vals]
                    if all(math.isfinite(v) for v in x) and len(set(x)) >= 0.7 * len(x):
                        digits = sorted(len(v.lstrip("-+").replace(".", "").lstrip("0").split("e")[0].split("E")[0]) for v in vals)
                        if digits[len(vals) // 2] >= 2:
                            found.append((j, start, _rounded(vals)))
            else:
                i += 1
    out = []
    for j, start, vals in found:
        beside = sum(1 for k, s, v in found if s == start and len(v) == len(vals))
        out.append((j, start, vals, beside))
    return out


# ---------------------------------------------------------------- one paper

def check_folder(folder: Path, index: dict[str, Any]) -> tuple[list[Finding], dict[str, Any]]:
    """Findings and a record of what was read, for one archived paper folder."""
    stats: dict[str, Any] = {"files_read": 0, "files_unread": [], "tables": 0, "columns": 0, "declared": False, "errors": []}
    text = ""
    art = folder / (index.get("article") or {}).get("name", "")
    if art.is_file():
        root = ET.parse(art).getroot()
        body = root.find(".//body")
        text = " ".join(body.itertext()) if body is not None else ""
        text += " " + " ".join(" ".join(c.itertext()) for c in root.iter("caption"))
    # A paper that says it simulates data is still checked, but its matches are only counted (stats["declared_hits"]),
    # never flagged: they show the check works on real files.
    stats["declared"] = bool(seeded_random.DECLARED.search(text))
    stats["declared_hits"] = []
    out: list[Finding] = []
    budget = MAX_RUNS_PAPER
    for f in index.get("files", []):
        if f.get("type") != "data":
            continue
        name, path = f["name"], folder / f["name"]
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in READ:
            stats["files_unread"].append(name)
            continue
        try:
            tables = list(_tables(name, path.read_bytes() if ext != "pdf" else b"", path))
        except (ValueError, RuntimeError, OSError, zipfile.BadZipFile, ET.ParseError, subprocess.TimeoutExpired, UnicodeError) as exc:
            stats["errors"].append(f"{name}: {type(exc).__name__}")
            continue
        stats["files_read"] += 1
        per_file = MAX_RUNS_FILE
        for where, rows in tables:
            stats["tables"] += 1
            head = " ".join(" ".join(r) for r in rows[:3])
            declared = stats["declared"] or bool(seeded_random.DECLARED.search(where + " " + head))
            for j, start, values, beside in runs(rows):
                if per_file <= 0 or budget <= 0:
                    break
                per_file -= 1
                budget -= 1
                stats["columns"] += 1
                hit = seeded_random.match(values, max(beside, 1))
                if not hit:
                    continue
                heading = next((normalise(rows[i][j]) for i in range(start - 1, -1, -1) if j < len(rows[i]) and normalise(rows[i][j])
                                and not _NUM.match(_clean(rows[i][j]))), "") if start else ""
                place = f"{name}, {where}, column {heading[:40] or j + 1}"
                if declared:
                    stats["declared_hits"].append({"place": place, "source": hit["source"], "seed": hit["seed"], "matched": hit["matched"]})
                    continue
                shown = values[hit["from_row"] - 1:hit["from_row"] - 1 + hit["matched"]]
                out.append(Finding(NAME, VERSION, TIER, "statistic", "", f"Supplementary file {name}", "; ".join(shown[:20]),
                                   f"{'All ' if hit['matched'] == len(values) else ''}{hit['matched']} values in a row in {place} equal the {hit['source']} sequence for seed {hit['seed']}, scaled and shifted. The paper does not mention simulated data.",
                                   {**hit, "file": name, "where": where, "column": j + 1, "first_row": start + 1},
                                   score=-math.log10(max(hit["chance"], 1e-300)), threshold=-math.log10(seeded_random.MAX_CHANCE)))
    return out, stats
