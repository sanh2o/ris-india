"""Tests for RIS-India live tracking Explorer API endpoints."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

MAIN_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = MAIN_DIR / "src"
EXP_API_DIR = MAIN_DIR / "explorer" / "api"
sys.path.insert(0, str(SRC_DIR))
sys.path.insert(0, str(EXP_API_DIR))

from pipeline.tracker_db import add_finding, connect_rw, init_db, log_event, upsert_paper  # noqa: E402
from server import create_server  # noqa: E402


class TestExplorerAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "test_ris.db"
        init_db(self.db_path)
        conn = connect_rw(self.db_path)
        try:
            upsert_paper(
                conn,
                paper_id="paper-001",
                doi="10.1000/pilot-001",
                title="Synthetic Pilot Biomedical Study",
                year=2023,
                venue="Journal of Test Biology",
                institution_name="Indian Institute of Science Bangalore",
                ror_id="04dese585",
                openalex_id="I59270414",
                tier="A",
                field_profile="biomedical_life_sciences",
                state="CANDIDATE",
                detectors_run=["image_copymove_phash"],
                highest_signal_tier="T1",
                findings_count=1,
                max_score_ratio=1.15,
                oa_source="europe_pmc",
                screened_at="2026-12-14T18:00:00Z",
                detector_versions={"image_copymove_phash": "0.1.0"},
            )
            add_finding(
                conn,
                finding_id="f-001",
                paper_id="paper-001",
                finding_type="image",
                detector_name="image_copymove_phash",
                detector_version="0.1.0",
                tier="T1",
                score=0.95,
                threshold=0.82,
                location="Fig 2 panels A and B",
                review_state="CANDIDATE",
                evidence={"panels": ["Fig 2A", "Fig 2B"], "transform": "180deg", "inliers": 42},
                source_context={"page": 4, "bbox": [50, 40, 110, 60], "prereg_version": "G0-test"},
            )
            log_event(
                conn,
                event_type="paper_screened",
                batch_label="Test Batch",
                tier="A",
                institution_name="Indian Institute of Science Bangalore",
                field_profile="biomedical_life_sciences",
                paper_id="paper-001",
                state="CANDIDATE",
                detail="1 image signal flagged for triage",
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

    def _get(self, path: str) -> tuple[int, bytes]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.read()

    def test_health_pulse_and_baseline(self):
        code, body = self._get("/api/health")
        self.assertEqual(code, 200)
        h = json.loads(body)
        self.assertTrue(h["ok"])
        self.assertEqual(h["legal_gate_s9"], "PENDING")

        code, body = self._get("/api/pulse")
        self.assertEqual(code, 200)
        pulse = json.loads(body)
        self.assertEqual(pulse["funnel"]["sampled"], 1)
        self.assertEqual(pulse["funnel"]["candidates"], 1)
        self.assertEqual(pulse["rw_summary"]["total_india_records"], 6889)

        code, body = self._get("/api/baseline")
        self.assertEqual(code, 200)
        base = json.loads(body)
        insts = base["institutions_alphabetical"]
        self.assertEqual(len(insts), 50)
        names = [x["display_name"].lower() for x in insts]
        self.assertEqual(names, sorted(names))
        self.assertTrue(all(x["rate"] is None for x in insts))

    def test_papers_findings_csv_and_s1_rejection(self):
        code, body = self._get("/api/papers?tier=A&q=Synthetic")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["paper_id"], "paper-001")
        self.assertNotIn("author", data["items"][0])

        code, csv_bytes = self._get("/api/papers?format=csv")
        self.assertEqual(code, 200)
        self.assertIn(b"paper-001", csv_bytes)
        self.assertNotIn(b"author", csv_bytes.lower())

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/papers?sort=author")
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
