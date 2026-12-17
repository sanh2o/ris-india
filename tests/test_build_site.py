"""The public lists: neutral flag wording, no flags the second look cleared, and the S2 word rule."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

MAIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MAIN / "src"), str(MAIN)]

from pipeline import build_site  # noqa: E402
from pipeline.tracker_db import init_db, connect_rw, upsert_paper  # noqa: E402


class TestCheckedList(unittest.TestCase):
    def test_rows_carry_diplomatic_flags(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "r.db"
            init_db(db)
            c = connect_rw(db)
            for pid, state, title in (("PMC1", "NO_SIGNAL", "A study of sleep"), ("PMC2", "CANDIDATE", "A study of diet"),
                                      ("PMC3", "AGENT_TRIAGED", "Crowns fabricated by milling"), ("PMC4", "NOT_SCREENED:no_oa", "Closed paper"),
                                      ("PMC5", "QUEUED", "Not yet taken")):
                upsert_paper(c, paper_id=pid, tier="Development", state=state, title=title, year=2020, venue="J", findings_count=1 if state in ("CANDIDATE", "AGENT_TRIAGED") else 0)
            c.execute(
                "INSERT INTO findings (paper_id, finding_type, detector_name, detector_version, tier, score, threshold, location, review_state, evidence_json, source_context_json, created_at) "
                "VALUES ('PMC2', 'number', 'number_mismatch', '0.1.0', 'T2', 1.0, 0.5, 'Table 2', 'CANDIDATE', '{}', '{}', '2026-12-16T00:00:00Z')"
            )
            upsert_paper(c, paper_id="PMC6", tier="Development", state="AGENT_TRIAGED", title="A study of rest", year=2020, venue="J", findings_count=1)
            c.execute(
                "INSERT INTO findings (finding_id, paper_id, finding_type, detector_name, detector_version, tier, location, source_context_json, created_at) "
                "VALUES ('PMC6-1', 'PMC6', 'statistic', 'count_percent', '0.3.2', 'T1', 'Table 1', '{\"second_look\": {\"verdict\": \"misread\"}}', '2026-12-16T00:00:00Z')"
            )
            c.commit()
            c.close()
            rows = {r["paper_id"]: r for r in build_site.checked_rows(db)}
        self.assertNotIn("PMC5", rows)
        self.assertEqual(rows["PMC1"]["public_status"], "No public finding")
        self.assertEqual(rows["PMC2"]["public_status"], "Automated flag for review: number mismatch between abstract and results (Table 2)")
        self.assertEqual(rows["PMC3"]["public_status"], "Automated flag for review: automated check triggered")
        self.assertEqual(rows["PMC4"]["public_status"], "Not screened: no open-access full text")
        self.assertEqual(rows["PMC3"]["title"], "")  # a word the S2 rule bans from public pages
        self.assertEqual(rows["PMC6"]["public_status"], "No public finding")  # its only flag was cleared on the second look
        for r in rows.values():
            self.assertEqual(set(r), {"paper_id", "doi", "title", "year", "journal", "field", "checked", "public_status"})

    def test_flags_that_are_not_published(self):
        w = build_site.build_flagged.withheld
        self.assertTrue(w("count_percent", {"section": "Results", "second_look": {"verdict": "explained"}}))
        self.assertTrue(w("text_overlap", {"section": "TOSCA Investigators"}))  # a list of people's names (S1)
        self.assertTrue(w("text_overlap", {"section": "AFFILIATIONS"}))
        self.assertFalse(w("text_overlap", {"section": "Results", "second_look": {"verdict": "holds"}}))
        self.assertFalse(w("count_percent", {"section": "", "second_look": None}))

    def test_markdown_subset(self):
        h = build_site.markdown("# x 1\n\n## Head\n\nText **b** and `c`.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- one\n- two")
        self.assertNotIn("<h2>x 1</h2>", h)
        for part in ("<h3>Head</h3>", "<b>b</b>", "<code>c</code>", "<td>1</td>", "<li>two</li>"):
            self.assertIn(part, h)


if __name__ == "__main__":
    unittest.main()
