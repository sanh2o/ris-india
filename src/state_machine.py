"""Single-state-at-a-time paper state machine for RIS-India (§5)."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

import yaml

STATES = (
    "QUEUED",
    "FETCHED",
    "SCREENED",
    "NO_SIGNAL",
    "CANDIDATE",
    "AGENT_TRIAGED",
    "HUMAN_REVIEWED",
    "DISMISSED",
    "EXTERNAL_REVIEWED",
    "DISCLOSED_PRIVATE",
    "PUBLIC",
    "RESOLVED",
)

NOT_SCREENED_REASONS = (
    "no_oa",
    "no_figures",
    "unsupported_field",
    "fetch_blocked",
    "non_english",
)

RESOLVED_OUTCOMES = (
    "correction",
    "retraction",
    "explained",
    "no_response",
)

ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "QUEUED": ("FETCHED",),
    "FETCHED": ("SCREENED",),
    "SCREENED": ("NO_SIGNAL", "CANDIDATE"),
    "NO_SIGNAL": (),
    "CANDIDATE": ("AGENT_TRIAGED",),
    "AGENT_TRIAGED": ("HUMAN_REVIEWED",),
    "HUMAN_REVIEWED": ("DISMISSED", "EXTERNAL_REVIEWED"),
    "DISMISSED": (),
    "EXTERNAL_REVIEWED": ("DISCLOSED_PRIVATE",),
    "DISCLOSED_PRIVATE": ("PUBLIC", "RESOLVED"),
    "PUBLIC": ("RESOLVED",),
    "RESOLVED": (),
}

AGENT_NAME_PATTERN = re.compile(
    r"\b(claude|codex|gemini|antigravity|gpt|openai|anthropic|agent|bot|llm|ai_assistant)\b",
    re.I,
)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DISCLOSURE_WAIT_DAYS = 60


class StateTransitionError(ValueError):
    """Raised when a paper state transition violates §5 or Safeguard S4."""


def safe_paper_filename(paper_id: str) -> str:
    """Convert a paper ID or DOI into a safe approval filename stem."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", paper_id.strip()).strip("_")


def is_valid_state(state: str) -> bool:
    """Return True if state is a valid §5 state or NOT_SCREENED:<reason>."""
    if state in STATES:
        return True
    if state.startswith("NOT_SCREENED:"):
        reason = state.split(":", 1)[1].strip()
        return reason in NOT_SCREENED_REASONS
    return False


def parse_approval_file(path: Path) -> dict:
    """Parse and validate YAML frontmatter of a human approval file (S4)."""
    if not path.is_file():
        raise StateTransitionError(f"Missing human approval file: {path}")
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.DOTALL)
    if not m:
        raise StateTransitionError(f"Approval file lacks YAML frontmatter: {path}")
    try:
        meta = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        raise StateTransitionError(f"Invalid YAML in approval file {path}: {exc}") from exc
    if not isinstance(meta, dict):
        raise StateTransitionError(f"Approval frontmatter must be a mapping: {path}")
    return meta


def validate_approval_file(
    path: Path,
    expected_decisions: Iterable[str],
    expected_paper_id: Optional[str] = None,
) -> dict:
    """Verify a human approval file satisfies S4 (date, human reviewer, decision, flag)."""
    meta = parse_approval_file(path)
    if meta.get("created_by_agent") is True:
        raise StateTransitionError(f"Approval file marked created_by_agent=true: {path}")
    if meta.get("signed_by_human") is not True:
        raise StateTransitionError(f"Approval file missing signed_by_human: true ({path})")

    date_val = str(meta.get("date", "")).strip()
    if not ISO_DATE_RE.match(date_val):
        raise StateTransitionError(f"Approval file invalid ISO date '{date_val}' in {path}")
    try:
        datetime.strptime(date_val, "%Y-%m-%d")
    except ValueError as exc:
        raise StateTransitionError(f"Approval file invalid calendar date '{date_val}': {exc}") from exc

    reviewer = str(meta.get("reviewer", "")).strip()
    if len(reviewer) < 2 or AGENT_NAME_PATTERN.search(reviewer):
        raise StateTransitionError(f"Approval file reviewer '{reviewer}' is invalid/non-human ({path})")

    decision = str(meta.get("decision", "")).strip()
    allowed = set(expected_decisions)
    if decision not in allowed:
        raise StateTransitionError(
            f"Approval decision '{decision}' not in {sorted(allowed)} ({path})"
        )

    if expected_paper_id is not None:
        recorded_id = str(meta.get("paper_id", "")).strip()
        if recorded_id and recorded_id != expected_paper_id:
            raise StateTransitionError(
                f"Approval paper_id '{recorded_id}' != '{expected_paper_id}' ({path})"
            )
    return meta


def validate_transition(
    paper_id: str,
    current_state: str,
    target_state: str,
    approvals_dir: Path,
    disclosed_at: Optional[datetime] = None,
    now: Optional[datetime] = None,
    resolved_outcome: Optional[str] = None,
) -> None:
    """Validate a single-step transition against §5, S4, and the 60-day wait."""
    if not is_valid_state(current_state):
        raise StateTransitionError(f"Invalid current state: {current_state}")
    if not is_valid_state(target_state):
        raise StateTransitionError(f"Invalid target state: {target_state}")

    if target_state.startswith("NOT_SCREENED:"):
        if current_state not in ("QUEUED", "FETCHED"):
            raise StateTransitionError(
                f"NOT_SCREENED transition only allowed from QUEUED/FETCHED, got {current_state}"
            )
        return

    allowed_next = ALLOWED_TRANSITIONS.get(current_state, ())
    if target_state not in allowed_next:
        raise StateTransitionError(
            f"Illegal transition {current_state} -> {target_state}; allowed: {allowed_next}"
        )

    approval_path = approvals_dir / f"{safe_paper_filename(paper_id)}.md"
    if target_state == "DISCLOSED_PRIVATE":
        validate_approval_file(
            approval_path,
            expected_decisions=("APPROVE_DISCLOSED_PRIVATE", "APPROVE_PUBLIC"),
            expected_paper_id=paper_id,
        )
    elif target_state == "PUBLIC":
        validate_approval_file(
            approval_path,
            expected_decisions=("APPROVE_PUBLIC",),
            expected_paper_id=paper_id,
        )
        if disclosed_at is None or now is None:
            raise StateTransitionError("PUBLIC transition requires disclosed_at and now timestamps")
        elapsed_days = (now - disclosed_at).total_seconds() / 86400.0
        if elapsed_days < DISCLOSURE_WAIT_DAYS:
            raise StateTransitionError(
                f"60-day disclosure wait not met: {elapsed_days:.1f} days elapsed"
            )
    elif target_state == "RESOLVED":
        if resolved_outcome not in RESOLVED_OUTCOMES:
            raise StateTransitionError(
                f"RESOLVED requires resolved_outcome in {RESOLVED_OUTCOMES}, got {resolved_outcome!r}"
            )
