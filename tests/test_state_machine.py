"""Tests for RIS-India §5 single-state-at-a-time state machine and S4/60-day gates."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC_DIR))

from state_machine import StateTransitionError, safe_paper_filename, validate_transition  # noqa: E402


def _write_approval(approvals_dir: Path, paper_id: str, reviewer: str, decision: str, signed: bool = True) -> None:
    approvals_dir.mkdir(parents=True, exist_ok=True)
    p = approvals_dir / f"{safe_paper_filename(paper_id)}.md"
    p.write_text(
        f"---\n"
        f"paper_id: \"{paper_id}\"\n"
        f"date: \"2026-12-14\"\n"
        f"reviewer: \"{reviewer}\"\n"
        f"decision: \"{decision}\"\n"
        f"signed_by_human: {'true' if signed else 'false'}\n"
        f"---\nHuman review note.\n",
        encoding="utf-8",
    )


class TestStateMachine(unittest.TestCase):
    def test_valid_full_lifecycle(self):
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "approvals"
            pid = "10.1000/test-001"
            for a, b in [
                ("QUEUED", "FETCHED"),
                ("FETCHED", "SCREENED"),
                ("SCREENED", "CANDIDATE"),
                ("CANDIDATE", "AGENT_TRIAGED"),
                ("AGENT_TRIAGED", "HUMAN_REVIEWED"),
                ("HUMAN_REVIEWED", "EXTERNAL_REVIEWED"),
            ]:
                validate_transition(pid, a, b, approvals)

            _write_approval(approvals, pid, "San H2O", "APPROVE_DISCLOSED_PRIVATE")
            validate_transition(pid, "EXTERNAL_REVIEWED", "DISCLOSED_PRIVATE", approvals)

            _write_approval(approvals, pid, "San H2O", "APPROVE_PUBLIC")
            t0 = datetime(2026, 12, 14, tzinfo=timezone.utc)
            validate_transition(
                pid,
                "DISCLOSED_PRIVATE",
                "PUBLIC",
                approvals,
                disclosed_at=t0,
                now=t0 + timedelta(days=60),
            )
            validate_transition(pid, "PUBLIC", "RESOLVED", approvals, resolved_outcome="explained")

    def test_cannot_skip_states(self):
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "approvals"
            with self.assertRaises(StateTransitionError):
                validate_transition("p1", "CANDIDATE", "PUBLIC", approvals)

    def test_disclosed_private_requires_human_approval(self):
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "approvals"
            with self.assertRaises(StateTransitionError):
                validate_transition("p1", "EXTERNAL_REVIEWED", "DISCLOSED_PRIVATE", approvals)

            _write_approval(approvals, "p1", "Claude Agent", "APPROVE_DISCLOSED_PRIVATE")
            with self.assertRaises(StateTransitionError):
                validate_transition("p1", "EXTERNAL_REVIEWED", "DISCLOSED_PRIVATE", approvals)

    def test_public_enforces_60_day_wait(self):
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "approvals"
            _write_approval(approvals, "p1", "Human Reviewer", "APPROVE_PUBLIC")
            t0 = datetime(2026, 12, 14, tzinfo=timezone.utc)
            with self.assertRaises(StateTransitionError):
                validate_transition(
                    "p1", "DISCLOSED_PRIVATE", "PUBLIC", approvals, disclosed_at=t0, now=t0 + timedelta(days=59)
                )
            validate_transition(
                "p1", "DISCLOSED_PRIVATE", "PUBLIC", approvals, disclosed_at=t0, now=t0 + timedelta(days=60)
            )

    def test_not_screened_validation(self):
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "approvals"
            validate_transition("p1", "QUEUED", "NOT_SCREENED:no_oa", approvals)
            with self.assertRaises(StateTransitionError):
                validate_transition("p1", "QUEUED", "NOT_SCREENED:invented_reason", approvals)
            with self.assertRaises(StateTransitionError):
                validate_transition("p1", "CANDIDATE", "NOT_SCREENED:no_oa", approvals)


if __name__ == "__main__":
    unittest.main()
