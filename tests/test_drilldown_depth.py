"""Acceptance test (§7.1): every finding type reaches L3 in <=3 clicks (findings) / <=4 (papers)."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

MAIN_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = MAIN_DIR / "src"
EXP_API_DIR = MAIN_DIR / "explorer" / "api"
sys.path.insert(0, str(SRC_DIR))
sys.path.insert(0, str(EXP_API_DIR))

from pipeline.tracker_db import add_finding, connect_rw, init_db, upsert_paper  # noqa: E402
from server import FINDING_TYPE_TO_VIEWER, create_server  # noqa: E402


class TestDrilldownDepth(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "drill.db"
        init_db(self.db_path)
        conn = connect_rw(self.db_path)
        try:
            upsert_paper(
                conn,
                paper_id="p-drill",
                doi="10.1000/drill",
                title="Drilldown Acceptance Paper",
                year=2024,
                institution_name="Indian Institute of Technology Bombay",
                tier="A",
                field_profile="biomedical_life_sciences",
                state="CANDIDATE",
                findings_count=6,
            )
            for idx, ftype in enumerate(FINDING_TYPE_TO_VIEWER.keys(), start=1):
                add_finding(
                    conn,
                    finding_id=f"f-{ftype}",
                    paper_id="p-drill",
                    finding_type=ftype,
                    detector_name=f"det_{ftype}",
                    detector_version="0.1.0",
                    tier="T1",
                    score=0.9,
                    threshold=0.8,
                    location=f"Page {idx}",
                    evidence={"note": f"sample {ftype}"},
                    source_context={"page": idx, "bbox": [10, 10, 80, 40], "oa_url": "https://example.org/oa"},
                )
            conn.commit()
        finally:
            conn.close()

        self.srv = create_server(host="127.0.0.1", port=0, db_path=self.db_path, main_dir=MAIN_DIR)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._td.cleanup()

    def _get_json(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/{path.lstrip('/')}", timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_all_six_finding_types_reach_l3_within_click_budget(self):
        # Path A: Papers view (L0 -> L1 [1] -> L2 [2] -> L3 [3] <= 4 clicks)
        l0_papers = self._get_json("/api/papers")
        l1_url = l0_papers["items"][0]["l1_url"]
        l1 = self._get_json(l1_url)
        self.assertEqual(l1["level"], "L1")
        self.assertEqual(len(l1["findings"]), 6)

        for card in l1["findings"]:
            # Click 2: L1 -> L2
            l2_l3 = self._get_json(card["l2_url"])
            self.assertEqual(l2_l3["level"], "L2_L3")
            # Click 3: expand L3 panel already present in payload
            self.assertIn("page", l2_l3["l3_source_context"])
            self.assertIn("bbox", l2_l3["l3_source_context"])

        # Path B: Findings view (L0 -> L2 [1] -> L3 [2] <= 3 clicks)
        l0_findings = self._get_json("/api/findings")
        self.assertEqual(l0_findings["total"], 6)
        for row in l0_findings["items"]:
            # Click 1: L0 -> L2
            l2_l3 = self._get_json(row["l2_url"])
            self.assertEqual(l2_l3["finding"]["finding_type"], row["finding_type"])
            # Click 2: toggle L3 source context
            self.assertIn("oa_url", l2_l3["l3_source_context"])


if __name__ == "__main__":
    unittest.main()
