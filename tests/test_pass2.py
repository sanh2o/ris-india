"""Pass 2: the random-number match on supplementary data files, in every format it reads, and how results are stored."""
import hashlib
import io
import json
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from importlib.util import find_spec
from pathlib import Path

MAIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MAIN), str(MAIN / "src")]
from detectors import seeded_random, seeded_random_files as srf  # noqa: E402

HAS_NUMPY = find_spec("numpy") is not None


def planted(n=40, seed=42):
    """Full-precision values: NumPy seed 42 randn, scaled to a mean of 13.2 and a spread of 0.9."""
    z = seeded_random.SOURCES["NumPy randn"][1](seed, n)
    return [repr(13.2 + 0.9 * float(v)) for v in z]


def clean(n=40):
    r = random.SystemRandom()
    return [repr(r.gauss(13.2, 0.9)) for _ in range(n)]


def xlsx(columns):
    """A minimal workbook: a header row of shared strings, then numbers, one column per list."""
    heads = [f"Group {i + 1}" for i in range(len(columns))]
    cells = "".join(f'<c r="{chr(65 + j)}1" t="s"><v>{j}</v></c>' for j in range(len(columns)))
    rows = [f'<row r="1">{cells}</row>'] + [
        f'<row r="{i + 2}">' + "".join(f'<c r="{chr(65 + j)}{i + 2}"><v>{col[i]}</v></c>' for j, col in enumerate(columns)) + "</row>"
        for i in range(len(columns[0]))]
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{h}</t></si>" for h in heads) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{''.join(rows)}</sheetData></worksheet>")
    return b.getvalue()


def docx(values):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    rows = "".join(f"<w:tr><w:tc><w:p><w:r><w:t>P{i + 1}</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>{v}</w:t></w:r></w:p></w:tc></w:tr>" for i, v in enumerate(values))
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", f"<w:document {w}><w:body><w:tbl>{rows}</w:tbl></w:body></w:document>")
    return b.getvalue()


def pdf(lines):
    """A one-page PDF in Courier, one text line per entry, built by hand (no PDF library needed)."""
    text = "BT /F1 9 Tf 40 800 Td 11 TL " + " ".join(f"({ln}) '" for ln in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def folder(root, files, body="Samples were measured twice."):
    """A paper folder as assets.fetch_paper writes it."""
    root.mkdir(parents=True)
    art = f"<article><body><sec><p>{body}</p></sec></body></article>".encode()
    (root / "PMC1.1.xml").write_bytes(art)
    listed = []
    for name, data in files.items():
        (root / name).write_bytes(data)
        listed.append({"name": name, "bytes": len(data), "md5": hashlib.md5(data).hexdigest(), "type": "data"})
    index = {"schema": 2, "pid": root.name, "version": "PMC1.1", "article": {"name": "PMC1.1.xml", "bytes": len(art), "md5": hashlib.md5(art).hexdigest()},
             "files": listed, "not_kept": [], "items": []}
    (root / "index.json").write_text(json.dumps(index))
    return index


class TestReaders(unittest.TestCase):
    def test_each_format_yields_its_numbers(self):
        vals = [f"{10 + i * 1.37:.2f}" for i in range(12)]
        rows = next(srf.read_xlsx(xlsx([vals])))[1]
        self.assertEqual(rows[0], ["Group 1"])
        self.assertEqual([r[0] for r in rows[1:]], vals)
        self.assertEqual([r[1] for r in next(srf.read_docx(docx(vals)))[1]], vals)
        self.assertEqual([r[1] for r in next(srf.read_delimited(("id,value\n" + "\n".join(f"{i},{v}" for i, v in enumerate(vals))).encode()))[1][1:]], vals)

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not installed")
    def test_pdf_columns_survive_layout(self):
        vals = [f"{10 + i * 1.37:.2f}" for i in range(12)]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s1.pdf"
            p.write_bytes(pdf(["Sample      Value"] + [f"S{i + 1:<10} {v}" for i, v in enumerate(vals)]))
            tables = list(srf.read_pdf(p))
        self.assertTrue(any([r[-1] for r in rows][-12:] == vals for _, rows in tables), tables)

    def test_runs_take_numbers_down_a_column(self):
        rows = [["id", "x"]] + [[str(i), f"{3.1 + i * 0.77:.3f}"] for i in range(10)] + [["", ""], ["note", "n/a"]]
        found = {j: (start, vals) for j, start, vals, _ in srf.runs(rows)}
        self.assertEqual(found[1][0], 1)
        self.assertEqual(len(found[1][1]), 10)
        self.assertNotIn(0, found)  # 0 to 9: one digit each, not a measurement

    def test_full_precision_is_rounded_to_six_figures(self):
        self.assertEqual(srf._rounded(["13.161234567890001", "2.5"]), ["13.1612", "2.5000"])
        self.assertEqual(srf._rounded(["13.16", "2.5"]), ["13.16", "2.5"])


@unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
class TestMatchInFiles(unittest.TestCase):
    def test_planted_column_is_found_in_every_format_and_clean_data_is_not(self):
        hit = planted()
        cases = {"s1.xlsx": xlsx([clean(), hit]), "s2.docx": docx(hit), "s3.csv": ("id,value\n" + "\n".join(f"{i},{v}" for i, v in enumerate(hit))).encode()}
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("raw/data.csv", "value\n" + "\n".join(hit))
        cases["s4.zip"] = b.getvalue()
        if shutil.which("pdftotext"):
            cases["s5.pdf"] = pdf(["Sample      Value"] + [f"S{i + 1:<10} {float(v):.3f}" for i, v in enumerate(hit[:30])])
        with tempfile.TemporaryDirectory() as d:
            for name, data in cases.items():
                root = Path(d) / name.replace(".", "_")
                index = folder(root, {name: data})
                findings, stats = srf.check_folder(root, index)
                self.assertEqual(stats["files_read"], 1, name)
                self.assertEqual(len(findings), 1, (name, stats))
                self.assertEqual((findings[0].evidence["source"], findings[0].evidence["seed"]), ("NumPy randn", 42), name)
            root = Path(d) / "clean"
            findings, stats = srf.check_folder(root, folder(root, {"c.xlsx": xlsx([clean(), clean()])}))
            self.assertEqual((findings, stats["columns"]), ([], 2))

    def test_papers_that_say_they_simulate_are_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "sim"
            findings, stats = srf.check_folder(root, folder(root, {"s.csv": ("v\n" + "\n".join(planted())).encode()}, body="We simulated data in R."))
            self.assertEqual((findings, stats["declared"]), ([], True))
            self.assertEqual(stats["declared_hits"][0]["seed"], 42)  # still checked, counted, not flagged

    def test_old_formats_are_listed_as_unread(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "old"
            _, stats = srf.check_folder(root, folder(root, {"a.xls": b"\xd0\xcf\x11\xe0", "b.doc": b"\xd0\xcf"}))
            self.assertEqual(sorted(stats["files_unread"]), ["a.xls", "b.doc"])


class TestStore(unittest.TestCase):
    def test_a_match_flags_a_clean_paper_and_pass_1_keeps_it(self):
        from pipeline import pass2, tracker_db
        with tempfile.TemporaryDirectory() as d:
            dbp = Path(d) / "p.db"
            tracker_db.init_db(dbp)
            main = tracker_db.connect_rw(dbp)
            tracker_db.upsert_paper(main, paper_id="PMC1", state="NO_SIGNAL")
            old = pass2.assets.ASSET_DIR
            pass2.assets.ASSET_DIR = Path(d) / "assets"
            try:
                rec = pass2.connect()
                f = {"kind": "statistic", "detector": "seeded_random_files", "version": "0.1.0", "tier": "T1", "score": 9.0, "threshold": 6.0,
                     "label": "Supplementary file s1.xlsx", "quote": "1; 2", "claim": "c", "evidence": {"file": "s1.xlsx"}}
                r = {"pid": "PMC1", "findings": [f], "version": "0.1.0", "stats": {"files_read": 1, "files_unread": [], "tables": 1, "columns": 2, "declared": False, "errors": [], "declared_hits": []}}
                self.assertEqual(pass2._store(main, rec, r), 1)
                self.assertEqual(pass2._store(main, rec, r), 1)  # stored again, not twice
                tracker_db.add_finding(main, finding_id="PMC1-1", paper_id="PMC1", finding_type="text", detector_name="x", detector_version="1", tier="T2")
                self.assertEqual(main.execute("SELECT state FROM papers").fetchone()[0], "CANDIDATE")
                self.assertEqual([r[0] for r in main.execute("SELECT finding_id FROM findings ORDER BY 1")], ["PMC1-1", "PMC1-p2-seeded_random_files-1"])
                # pass 1 re-checking the paper deletes only its own findings
                main.execute("DELETE FROM findings WHERE paper_id = ? AND finding_id NOT LIKE ?", ("PMC1", "PMC1-p2-%"))
                self.assertEqual([r[0] for r in main.execute("SELECT finding_id FROM findings")], ["PMC1-p2-seeded_random_files-1"])
                pass2._store(main, rec, {"pid": "PMC3", "error": "BadZipFile: x", "version": "0.1.0"})
                rec.commit()
                self.assertEqual(pass2.due(["PMC1", "PMC2", "PMC3"]), ["PMC2"])  # a failure waits for a new version
            finally:
                pass2.assets.ASSET_DIR = old


if __name__ == "__main__":
    unittest.main()
