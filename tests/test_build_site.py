"""The list of papers checked must not tell flagged papers apart, and must pass the S2 word rule."""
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
    def test_rows_carry_no_result(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "r.db"
            init_db(db)
            c = connect_rw(db)
            for pid, state, title in (("PMC1", "NO_SIGNAL", "A study of sleep"), ("PMC2", "CANDIDATE", "A study of diet"),
                                      ("PMC3", "AGENT_TRIAGED", "Crowns fabricated by milling"), ("PMC4", "NOT_SCREENED:no_oa", "Closed paper"),
                                      ("PMC5", "QUEUED", "Not yet taken")):
                upsert_paper(c, paper_id=pid, tier="Development", state=state, title=title, year=2020, venue="J", findings_count=1 if state == "CANDIDATE" else 0)
            c.commit()
            c.close()
            rows = {r["paper_id"]: r for r in build_site.checked_rows(db)}
        self.assertNotIn("PMC5", rows)
        self.assertEqual({rows[p]["public_status"] for p in ("PMC1", "PMC2", "PMC3")}, {"No public finding"})
        self.assertEqual(rows["PMC4"]["public_status"], "Not screened: no open-access full text")
        self.assertEqual(rows["PMC3"]["title"], "")  # a word the S2 rule bans from public pages
        for r in rows.values():
            self.assertEqual(set(r), {"paper_id", "doi", "title", "year", "journal", "field", "checked", "public_status"})

    def test_markdown_subset(self):
        h = build_site.markdown("# x 1\n\n## Head\n\nText **b** and `c`.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- one\n- two")
        self.assertNotIn("<h2>x 1</h2>", h)
        for part in ("<h3>Head</h3>", "<b>b</b>", "<code>c</code>", "<td>1</td>", "<li>two</li>"):
            self.assertIn(part, h)


if __name__ == "__main__":
    unittest.main()
