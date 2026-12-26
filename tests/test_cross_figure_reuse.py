"""Tests for Phase 4 cross_figure_reuse detector and private triage store."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

MAIN_DIR = Path(__file__).resolve().parents[1]
for _p in (str(MAIN_DIR), str(MAIN_DIR / "src"), str(MAIN_DIR / "explorer" / "api")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import cv2
    import numpy as np
    HAS_CV = True
except ImportError:
    HAS_CV = False

import triage_store  # noqa: E402


def _synthetic_photo(seed: int, size: int = 220) -> "np.ndarray":
    """Generate a richly textured, photograph-like grayscale image with multi-scale grain."""
    rng = np.random.default_rng(seed)
    base = rng.normal(128, 35, (size // 4, size // 4)).astype(np.float32)
    smooth = cv2.resize(base, (size, size), interpolation=cv2.INTER_CUBIC)
    fine = rng.normal(0, 14, (size, size)).astype(np.float32)
    fine = cv2.GaussianBlur(fine, (0, 0), 0.9)
    # Add distinct circular/blob features for SIFT keypoints
    img = np.clip(smooth + fine, 0, 255).astype(np.uint8)
    for _ in range(35):
        cx = int(rng.integers(15, size - 15))
        cy = int(rng.integers(15, size - 15))
        rad = int(rng.integers(4, 14))
        col = int(rng.integers(20, 235))
        cv2.circle(img, (cx, cy), rad, col, -1)
    img = cv2.GaussianBlur(img, (3, 3), 0.6)
    return img


@unittest.skipUnless(HAS_CV, "OpenCV + NumPy required (~/risdata/venv)")
class TestCrossFigureReuse(unittest.TestCase):
    def test_dihedral_exact_symmetry_and_photometric_invariance(self) -> None:
        from detectors import cross_figure_reuse as cfr

        img = _synthetic_photo(101)
        v0 = cfr.dct64(img)
        self.assertIsNotNone(v0)
        views = np.stack([mat[0] for _, mat in cfr.dihedral_views(v0[None, :])])

        spatials = [
            img, cv2.flip(img, 1), cv2.flip(img, 0), cv2.flip(img, -1),
            img.T, cv2.flip(img.T, 1), cv2.flip(img.T, 0), cv2.flip(img.T, -1),
        ]
        for s in spatials:
            vs = cfr.dct64(s)
            self.assertGreater(float((views @ vs).max()), 0.999)

        # Brightness + contrast shift + JPEG recompression
        mod = np.clip(img.astype(np.float32) * 1.35 - 25.0, 0, 255).astype(np.uint8)
        ok, buf = cv2.imencode(".jpg", mod, [cv2.IMWRITE_JPEG_QUALITY, 70])
        self.assertTrue(ok)
        mod_jpg = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
        self.assertGreater(float(np.dot(v0, cfr.dct64(mod_jpg))), 0.96)

    def test_find_candidates_catches_rotated_duplicate_and_rejects_templates(self) -> None:
        from detectors import cross_figure_reuse as cfr

        p_dup = _synthetic_photo(202)
        p_dup_rot90 = cv2.rotate(p_dup, cv2.ROTATE_90_CLOCKWISE)
        p_dup_mir = cv2.flip(p_dup, 1)
        p_tmpl = _synthetic_photo(303)

        blobs: list[bytes] = []
        pids: list[str] = []
        row_ids: list[int] = []

        # Plant a real cross-paper duplicate (original + rot90) and a same-paper duplicate (should be ignored)
        for idx, (pid, im) in enumerate(
            [
                ("PMC1001", p_dup),
                ("PMC1001", p_dup_mir),   # same paper -> must NOT be matched
                ("PMC2002", p_dup_rot90),  # different paper, rotated 90 deg -> MUST match
            ],
            1,
        ):
            blobs.append(cfr.quantize_vec(cfr.dct64(im)))
            pids.append(pid)
            row_ids.append(idx)

        # Plant 6 unrelated noise photos
        for k in range(6):
            blobs.append(cfr.quantize_vec(cfr.dct64(_synthetic_photo(400 + k))))
            pids.append(f"PMC300{k}")
            row_ids.append(10 + k)

        # Plant a ubiquitous template appearing in 6 distinct papers with max_cluster_papers=3 -> must be rejected
        for k in range(6):
            blobs.append(cfr.quantize_vec(cfr.dct64(p_tmpl)))
            pids.append(f"PMC900{k}")
            row_ids.append(50 + k)

        mat = cfr.dequantize_matrix(blobs)
        cands, stats = cfr.find_candidates(mat, pids, row_ids, threshold=0.93, max_cluster_papers=3)
        pairs = {(c["pid_a"], c["pid_b"]) for c in cands}
        self.assertIn(("PMC1001", "PMC2002"), pairs)
        self.assertNotIn(("PMC1001", "PMC1001"), pairs)
        self.assertFalse(any(p.startswith("PMC900") for pair in pairs for p in pair))
        self.assertGreaterEqual(stats["template_panels"], 4)

    def test_verify_panel_pair_and_render_thumb(self) -> None:
        from detectors import cross_figure_reuse as cfr

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            a = _synthetic_photo(501, 240)
            b_dup = cv2.flip(cv2.rotate(a, cv2.ROTATE_90_CLOCKWISE), 1)
            b_diff = _synthetic_photo(502, 240)

            pa, pb_dup, pb_diff = td / "a.jpg", td / "b_dup.jpg", td / "b_diff.jpg"
            cv2.imwrite(str(pa), a)
            cv2.imwrite(str(pb_dup), b_dup)
            cv2.imwrite(str(pb_diff), b_diff)

            hit = cfr.verify_panel_pair(pa, (0, 0, 240, 240), pb_dup, (0, 0, 240, 240))
            self.assertIsNotNone(hit)
            self.assertGreaterEqual(hit["ncc"], 0.94)
            self.assertTrue(hit["mirrored"])

            miss = cfr.verify_panel_pair(pa, (0, 0, 240, 240), pb_diff, (0, 0, 240, 240))
            self.assertIsNone(miss)

            out_thumb = td / "cmp.jpg"
            ok = cfr.render_comparison_thumb(
                pa, (0, 0, 240, 240), "PMC1 Fig 1",
                pb_dup, (0, 0, 240, 240), "PMC2 Fig 3",
                "CROSS-PAPER test", out_thumb, region_b=hit["region"],
            )
            self.assertTrue(ok)
            self.assertTrue(out_thumb.is_file())
            self.assertGreater(out_thumb.stat().st_size, 5000)


class TestTriageStore(unittest.TestCase):
    def test_review_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "reviews.sqlite"
            res = triage_store.set_review("shortlist:PMC12550145", "confirmed_issue", "Verified seed 42", db_path=db)
            self.assertTrue(res["ok"])
            revs = triage_store.get_reviews(db_path=db)
            self.assertEqual(revs["shortlist:PMC12550145"]["verdict"], "confirmed_issue")
            self.assertEqual(revs["shortlist:PMC12550145"]["note"], "Verified seed 42")

            triage_store.set_review("shortlist:PMC12550145", "", "", db_path=db)
            self.assertEqual(triage_store.get_reviews(db_path=db), {})

            with self.assertRaises(ValueError):
                triage_store.set_review("shortlist:PMC12550145", "invalid_state", "", db_path=db)


if __name__ == "__main__":
    unittest.main()
