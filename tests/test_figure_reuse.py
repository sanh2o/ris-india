"""Pass 2, level 5: repeated photographs, on made-up textures (no paper's images are stored in the tests)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

MAIN = Path(__file__).resolve().parents[1]
for p in (MAIN / "src", MAIN):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

try:
    import cv2
    import numpy as np
    from detectors import figure_reuse as F
except ImportError:
    cv2 = None


def texture(seed, h=260, w=320):
    r = np.random.default_rng(seed)
    x = sum(cv2.GaussianBlur(r.normal(0, 1, (h, w)).astype(np.float32), (0, 0), s) * s * k for s, k in ((1.5, 1), (4, 1.2), (12, 1.5)))
    return np.clip(125 + 32 * (x - x.mean()) / x.std(), 0, 235).astype(np.uint8)


def page(*panels, gap=14):
    h = max(p.shape[0] for p in panels)
    cells = []
    for p in panels:
        c = np.full((h, p.shape[1] + gap), 255, np.uint8)
        c[:p.shape[0], :p.shape[1]] = p
        cells.append(c)
    return np.hstack(cells)


@unittest.skipIf(cv2 is None, "OpenCV is only in ~/risdata/venv")
class FigureReuse(unittest.TestCase):
    def run_on(self, figs, caption="Micrographs of samples.", body=""):
        with tempfile.TemporaryDirectory() as d:
            files, items = [], []
            for i, (name, img) in enumerate(figs.items()):
                cv2.imwrite(str(Path(d) / name), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
                files.append({"name": name, "type": "image"})
                items.append({"id": f"f{i}", "kind": "figure", "label": f"Fig. {i + 1}", "caption": caption, "files": [name], "cited_in": []})
            return F.check_folder(Path(d), {"files": files, "items": items}, body=body)

    def test_copy_in_another_figure(self):
        a, b, c = texture(1), texture(2), texture(3)
        found, _ = self.run_on({"g1.jpg": page(a, b), "g2.jpg": page(c, a)})
        self.assertEqual([f.label for f in found], ["Fig. 1 and Fig. 2"])
        self.assertNotIn("manipul", found[0].claim.lower())

    def test_mirrored_copy_carries_a_caution(self):
        a = texture(4)
        found, _ = self.run_on({"g1.jpg": page(a, cv2.flip(a, 1))})
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].evidence["mirrored"] and found[0].evidence["rule_out"])

    def test_copy_beside_the_original_without_a_gap(self):
        a = texture(5)
        found, stats = self.run_on({"g1.jpg": np.hstack([a, texture(6), a])})
        self.assertEqual((stats["panels"], len(found)), (1, 1))

    def test_different_photographs(self):
        found, stats = self.run_on({f"g{k}.jpg": page(texture(10 + 2 * k), texture(11 + 2 * k)) for k in range(5)})
        self.assertEqual((stats["photos"], found), (10, []))

    def test_expected_reuse_is_counted_not_flagged(self):
        a = texture(7)
        figs = {"g1.jpg": page(a, a)}
        for kw in ({"caption": "Merged image and single channels."}, {"body": "image segmentation " * 3}, {"caption": "Schematic of the setup."}):
            found, stats = self.run_on(figs, **kw)
            self.assertEqual((found, len(stats["explained"])), ([], 1), kw)

    def test_enlargement(self):
        a = texture(8)
        figs = {"g1.jpg": page(a, cv2.resize(a[60:200, 60:220], None, fx=1.8, fy=1.8))}
        self.assertEqual(self.run_on(figs)[0], [])          # never flagged
        limit, F.MIN_NCC = F.MIN_NCC, 0.85                  # resampling lowers the agreement; when it still matches, the reason is kept
        try:
            found, stats = self.run_on(figs)
        finally:
            F.MIN_NCC = limit
        self.assertEqual((found, [e["why"] for e in stats["explained"]]), ([], ["scale"]))

    def test_smooth_match_is_set_apart(self):
        a = cv2.GaussianBlur(texture(9), (0, 0), 3)
        found, stats = self.run_on({"g1.jpg": page(a, a)})
        self.assertEqual(found, [])
        self.assertTrue(all(e["why"] == "smooth" for e in stats["explained"]))

    def test_one_figure_supplied_in_two_files(self):
        self.assertTrue(F._same_file("F0004_PB.jpg", "F0004_OC.jpg"))
        self.assertFalse(F._same_file("g1.jpg", "g10.jpg"))

    def test_charts_are_not_photographs(self):
        img = np.full((300, 400), 255, np.uint8)
        for k in range(8):
            cv2.rectangle(img, (30 + 45 * k, 290 - 30 * k), (60 + 45 * k, 290), 90, -1)
        self.assertFalse(F.photographic(img))


if __name__ == "__main__":
    unittest.main()
