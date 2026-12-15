"""Figure and data archive: what the text says about each file, which files are kept, and the archive round trip."""
import gzip
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pipeline import assets  # noqa: E402

JATS = """<article xmlns:xlink="http://www.w3.org/1999/xlink"><body>
<sec><title>2. Results</title>
<p>Cells grew well. Viability fell to 40% after treatment (<xref ref-type="fig" rid="F1">Figure 1</xref>). Table data agree.</p>
<p>Raw counts are given in <xref ref-type="supplementary-material" rid="S1">Supplementary File 1</xref>.</p>
<fig id="F1"><label>Figure 1</label><caption><p>Viability by dose.</p></caption><graphic xlink:href="paper-g001"/></fig>
</sec>
<supplementary-material id="S1"><label>Supplementary File 1</label><media xlink:href="paper-s001.xlsx"/></supplementary-material>
</body></article>"""


class TestLinkMap(unittest.TestCase):
    def test_each_item_has_caption_file_and_citing_sentence(self):
        items = {it["id"]: it for it in assets.link_map(ET.fromstring(JATS))["items"]}
        fig = items["F1"]
        self.assertEqual((fig["kind"], fig["label"], fig["caption"], fig["files"]), ("figure", "Figure 1", "Viability by dose.", ["paper-g001"]))
        self.assertEqual(fig["section"], "2. Results")
        self.assertEqual(fig["cited_in"], [{"section": "2. Results", "sentence": "Viability fell to 40% after treatment (Figure 1)."}])
        self.assertEqual(items["S1"]["files"], ["paper-s001.xlsx"])
        self.assertIn("Supplementary File 1", items["S1"]["cited_in"][0]["sentence"])


class TestChoose(unittest.TestCase):
    def test_video_and_oversize_files_are_left_out(self):
        md5 = "0" * 32
        meta = {"media_urls": [f"s3://pmc-oa-opendata/PMC1.1/{n}?md5={md5}" for n in ("a.jpg", "b.mp4", "c.xlsx")]}
        keep, skip = assets.choose(meta, {"PMC1.1/a.jpg": 10, "PMC1.1/b.mp4": 10, "PMC1.1/c.xlsx": assets.MAX_FILE + 1})
        self.assertEqual([f["name"] for f in keep], ["a.jpg"])
        self.assertEqual(keep[0]["md5"], md5)
        self.assertEqual(sorted(f["why"] for f in skip), ["over 50 MB", "video or audio"])


def _folder(p, pid):
    """A staged paper as fetch_paper writes it: article XML, one figure, index.json linking them."""
    p.mkdir(parents=True)
    xml, img = b"<article/>", pid.encode() * 100
    (p / f"{pid}.1.xml").write_bytes(xml)
    (p / "g1.jpg").write_bytes(img)
    md5 = lambda b: hashlib.md5(b).hexdigest()  # noqa: E731
    (p / "index.json").write_text(json.dumps({
        "schema": 2, "pid": pid, "version": f"{pid}.1", "article": {"name": f"{pid}.1.xml", "bytes": len(xml), "md5": md5(xml)},
        "files": [{"name": "g1.jpg", "bytes": len(img), "md5": md5(img)}], "not_kept": [],
        "items": [{"id": "F1", "files": ["g1.jpg"], "missing": []}, {"id": "S1", "files": ["s1.xlsx"], "missing": ["s1.xlsx"]}]}))


class TestCheckLinks(unittest.TestCase):
    def test_sound_folder_passes_and_each_break_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "PMC9"
            _folder(p, "PMC9")
            self.assertEqual(assets.check_links(p), [])
            index = json.loads((p / "index.json").read_text())
            index["items"].append({"id": "F2", "files": ["g2"], "missing": []})
            (p / "index.json").write_text(json.dumps(index))
            (p / "stray.png").write_bytes(b"x")
            (p / "PMC9.1.xml").unlink()
            self.assertEqual(sorted(assets.check_links(p)), ["broken link: F2 -> g2", "listed but absent: PMC9.1.xml", "not listed: stray.png"])


@unittest.skipUnless(shutil.which("rclone"), "rclone is not installed")
class TestPackRoundTrip(unittest.TestCase):
    def test_pack_upload_check_and_clean_up(self):
        with tempfile.TemporaryDirectory() as d:
            old = assets.ASSET_DIR
            assets.ASSET_DIR = Path(d) / "assets"
            try:
                db = assets.connect()
                for pid in ("PMC1", "PMC2", "PMC3"):
                    _folder(assets.ASSET_DIR / "staging" / pid, pid)
                    assets._save(db, {"pid": pid, "state": "staged"})
                (assets.ASSET_DIR / "staging" / "PMC3" / "g1.jpg").write_bytes(b"changed")  # damaged: must stay out
                db.commit()
                assets._pack_ready(db, flush=True)
                tar_path = assets.ASSET_DIR / "packs" / "ris-assets-00001.tar"
                self.assertTrue(tar_path.is_file())
                with tarfile.open(tar_path) as t:
                    self.assertIn("PMC2/g1.jpg", t.getnames())
                md5 = hashlib.md5(tar_path.read_bytes()).hexdigest()
                remote = Path(d) / "remote"
                self.assertEqual(assets.upload(db, str(remote)), 1)
                self.assertFalse(tar_path.exists())
                self.assertEqual(hashlib.md5((remote / "packs" / "ris-assets-00001.tar").read_bytes()).hexdigest(), md5)
                self.assertTrue((remote / "packs" / "ris-assets-00001.manifest.json.gz").is_file())
                self.assertEqual(dict(db.execute("SELECT pid, state FROM papers")), {"PMC1": "uploaded", "PMC2": "uploaded", "PMC3": "error"})
                self.assertFalse((assets.ASSET_DIR / "staging" / "PMC1").exists())
                kept = json.loads(gzip.decompress((assets.ASSET_DIR / "index" / "PMC1.json.gz").read_bytes()))
                self.assertEqual(kept["version"], "PMC1.1")
            finally:
                assets.ASSET_DIR = old


if __name__ == "__main__":
    unittest.main()
