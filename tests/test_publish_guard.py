"""Tests for Safeguards S1–S9 in publish_guard.py (including planted-violation tests)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC_DIR))

from guards.publish_guard import run_all_guards  # noqa: E402

MAIN_ROOT = Path(__file__).resolve().parents[1]


def _make_clean_sandbox(tmpdir: Path, clear_s9: bool = False) -> Path:
    root = tmpdir / "main"
    for sub in ("config", "data/public", "data/interim", "docs", "approvals", "outbox", "src/guards", "detectors", "explorer"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(MAIN_ROOT / "config" / "thresholds.yaml", root / "config" / "thresholds.yaml")
    shutil.copy2(MAIN_ROOT / "README.md", root / "README.md")
    (root / "PROJECT_SUMMARY.md").write_text("# Summary\n", encoding="utf-8")
    (root / "data" / "public" / "corrections.json").write_text('{"corrections": []}\n', encoding="utf-8")
    if clear_s9:
        (root / "DECISIONS.md").write_text(
            "# DECISIONS\n- Legal gate (S9): CLEARED\n- date: 2026-12-14\n- recorded_by: San H2O\n",
            encoding="utf-8",
        )
    else:
        (root / "DECISIONS.md").write_text("# DECISIONS\n- **Legal gate (S9): PENDING**\n", encoding="utf-8")
    return root


def _write_valid_approval(root: Path, paper_id: str, decision: str = "APPROVE_PUBLIC") -> None:
    safe = paper_id.replace("/", "_")
    (root / "approvals" / f"{safe}.md").write_text(
        f"---\npaper_id: \"{paper_id}\"\ndate: \"2026-12-14\"\nreviewer: \"San H2O\"\n"
        f"decision: \"{decision}\"\nsigned_by_human: true\n---\nApproved.\n",
        encoding="utf-8",
    )


def _rules_from(root: Path) -> set[str]:
    return {v.rule for v in run_all_guards(root)}


class TestPublishGuard(unittest.TestCase):
    def test_real_workspace_passes(self):
        violations = run_all_guards(MAIN_ROOT)
        self.assertEqual(violations, [], f"Unexpected violations in real workspace: {[v.format() for v in violations]}")

    def test_s1_planted_author_column_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "data" / "public" / "bad_table.json").write_text(
                json.dumps([{"institution": "IIT Bombay", "author": "Jane Doe", "count": 1}]),
                encoding="utf-8",
            )
            self.assertIn("S1", _rules_from(root))

    def test_s2_planted_intent_word_in_public_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "docs" / "summary.md").write_text(
                "This dataset detected fraudulent work in multiple journals.\n",
                encoding="utf-8",
            )
            self.assertIn("S2", _rules_from(root))

    def test_s2_readme_allowlist_only_inside_block(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            self.assertNotIn("S2", _rules_from(root))
            readme = root / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\nThis paper is a fake result.\n", encoding="utf-8")
            self.assertIn("S2", _rules_from(root))

    def test_s2_checked_index_unflagged_journal_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "docs" / "checked" / "data").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "checked" / "2020").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "data").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "checked" / "data" / "2020.json").write_text(
                json.dumps([{
                    "paper_id": "PMC7508510",
                    "doi": "10.1016/s1361-3723(20)30098-1",
                    "title": "Why is phishing still successful?",
                    "year": 2020,
                    "journal": "Computer Fraud & Security",
                    "field": "computer science",
                    "checked": "2026-12-21",
                    "public_status": "No public finding",
                }]),
                encoding="utf-8",
            )
            (root / "docs" / "data" / "checked_papers_2020.csv").write_text(
                "paper_id,doi,title,year,journal,field,checked,public_status\n"
                "PMC7508510,10.1016/s1361-3723(20)30098-1,Why is phishing still successful?,2020,Computer Fraud & Security,computer science,2026-12-21,No public finding\n",
                encoding="utf-8",
            )
            (root / "docs" / "checked" / "2020" / "9.html").write_text(
                '<html><body><table><tbody><tr><td><a href="https://pmc.ncbi.nlm.nih.gov/articles/PMC7508510/">Why is phishing still successful?</a>'
                '<div class="dim small">PMC7508510</div></td><td>Computer Fraud &amp; Security</td>'
                '<td>computer science</td><td>2026-12-21</td><td>No public finding</td></tr></tbody></table></body></html>',
                encoding="utf-8",
            )
            self.assertNotIn("S2", _rules_from(root))

    def test_s2_checked_index_status_or_flagged_still_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "docs" / "checked" / "data").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "checked" / "data" / "2020.json").write_text(
                json.dumps([{
                    "paper_id": "PMC999",
                    "doi": "10.1000/bad",
                    "title": "Sample study",
                    "year": 2020,
                    "journal": "Computer Fraud & Security",
                    "field": "computer science",
                    "checked": "2026-12-21",
                    "public_status": "Automated flag for review: possible fraud",
                }]),
                encoding="utf-8",
            )
            self.assertIn("S2", _rules_from(root))
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "docs" / "index.html").write_text("<p>Computer Fraud &amp; Security</p>", encoding="utf-8")
            self.assertIn("S2", _rules_from(root))

    def test_s3_diplomatic_automated_flag_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "data" / "public" / "checked.json").write_text(
                json.dumps([{"paper_id": "PMC123", "doi": "10.1000/abc", "public_status": "Automated flag for review: number mismatch between abstract and results (Table 2)"}]),
                encoding="utf-8",
            )
            self.assertEqual(_rules_from(root), set())

    def test_s3_planted_candidate_with_doi_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "data" / "public" / "leak.json").write_text(
                json.dumps([{"doi": "10.1000/abc", "state": "CANDIDATE"}]),
                encoding="utf-8",
            )
            self.assertIn("S3", _rules_from(root))

    def test_s4_planted_public_item_missing_approval_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td), clear_s9=True)
            (root / "data" / "public" / "pub.json").write_text(
                json.dumps([{
                    "paper_id": "p1",
                    "doi": "10.1000/p1",
                    "state": "PUBLIC",
                    "detector_name": "image_copymove_phash",
                    "detector_version": "0.1.0",
                    "threshold": 0.92,
                    "evidence_ref": "evidence/p1_fig2.png",
                    "source_location": "Fig. 2 panels A and B",
                }]),
                encoding="utf-8",
            )
            self.assertIn("S4", _rules_from(root))

    def test_s4_planted_agent_signed_approval_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td), clear_s9=True)
            (root / "approvals" / "p1.md").write_text(
                "---\npaper_id: \"p1\"\ndate: \"2026-12-14\"\nreviewer: \"Gemini Agent\"\n"
                "decision: \"APPROVE_PUBLIC\"\nsigned_by_human: true\n---\n",
                encoding="utf-8",
            )
            self.assertIn("S4", _rules_from(root))

    def test_s5_planted_outbound_email_code_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "src" / "mailer.py").write_text("import smtplib\n", encoding="utf-8")
            self.assertIn("S5", _rules_from(root))

    def test_s6_planted_small_sample_missing_ci_and_bad_sort_fail(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "data" / "public" / "rates.json").write_text(
                json.dumps([
                    {"institution": "Zebra Inst", "rate": 0.05, "n_screened": 150},
                    {"institution": "Alpha Inst", "rate": 0.02, "n_screened": 250, "ci_low": 0.01, "ci_high": 0.04, "comparator_group": "Tier C"},
                ]),
                encoding="utf-8",
            )
            violations = run_all_guards(root)
            s6_msgs = [v.message for v in violations if v.rule == "S6"]
            self.assertTrue(any("< 200" in m for m in s6_msgs))
            self.assertTrue(any("ci_low" in m for m in s6_msgs))
            self.assertTrue(any("comparator_group" in m for m in s6_msgs))
            self.assertTrue(any("alphabetically" in m for m in s6_msgs))

    def test_s7_planted_public_claim_missing_provenance_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td), clear_s9=True)
            _write_valid_approval(root, "p1")
            (root / "data" / "public" / "pub.json").write_text(
                json.dumps([{"paper_id": "p1", "doi": "10.1000/p1", "state": "PUBLIC"}]),
                encoding="utf-8",
            )
            self.assertIn("S7", _rules_from(root))

    def test_s8_planted_unpublished_correction_blocks_push(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td))
            (root / "data" / "public" / "corrections.json").write_text(
                json.dumps({"corrections": [{"id": "c1", "status": "pending", "published_on_dashboard": False}]}),
                encoding="utf-8",
            )
            self.assertIn("S8", _rules_from(root))

    def test_s9_planted_public_item_before_legal_gate_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = _make_clean_sandbox(Path(td), clear_s9=False)
            _write_valid_approval(root, "p1")
            (root / "data" / "public" / "pub.json").write_text(
                json.dumps([{
                    "paper_id": "p1",
                    "doi": "10.1000/p1",
                    "state": "PUBLIC",
                    "detector_name": "image_copymove_phash",
                    "detector_version": "0.1.0",
                    "threshold": 0.92,
                    "evidence_ref": "evidence/p1_fig2.png",
                    "source_location": "Fig. 2 panels A and B",
                }]),
                encoding="utf-8",
            )
            self.assertEqual(_rules_from(root), {"S9"})


if __name__ == "__main__":
    unittest.main()
