#!/usr/bin/env python3
"""Automated Safeguards S1–S9 publish guard for RIS-India.

Blocks any push or public export that violates §2 safeguards:
  S1: Paper/figure unit only — no author-keyed tables, sorts, or aggregates publicly.
  S2: Evidence, never intent — no accusatory/intent words in public text (allowlist: README S2 box).
  S3: Publicly checked papers may carry objective, diplomatic automated flags ('Automated flag for review: ...') without exposing raw private states.
  S4: Human-written signed approval required for DISCLOSED_PRIVATE and formal PUBLIC/RESOLVED case records.
  S5: Agents never contact anyone or post anywhere (no outbound mail/social code; outbox drafts only).
  S6: Institution x field rates require n >= 200, 95% CIs, comparator, alphabetical order.
  S7: Every public claim links to detector version, threshold, evidence, and source location.
  S8: Corrections come first (unpublished/unresolved correction blocks every push).
  S9: Legal gate (DECISIONS.md must record independent BNS s.356 legal advice before formal PUBLIC case records; objective automated review flags are permitted with diplomatic S2-compliant language).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

# Allow running both as `python3 main/src/guards/publish_guard.py` and as module import.
_SRC_DIR = Path(__file__).resolve().parent.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from state_machine import (  # noqa: E402
    AGENT_NAME_PATTERN,
    ISO_DATE_RE,
    StateTransitionError,
    safe_paper_filename,
    validate_approval_file,
)

S1_FORBIDDEN_KEYS = {
    "author",
    "authors",
    "author_id",
    "author_name",
    "author_names",
    "orcid",
    "researcher",
    "researcher_id",
    "investigator",
    "by_author",
    "sort_by_author",
    "group_by_author",
    "author_rank",
}

S2_FORBIDDEN_RE = re.compile(
    r"\b(fraud|fraudulent|fake|scam|cheat|cheating|fabricated|fabrication|dishonest|dishonesty)\b",
    re.I,
)
S2_START = "<!-- S2-RULE-EXPLANATION:START -->"
S2_END = "<!-- S2-RULE-EXPLANATION:END -->"
S2_MAX_ALLOWLIST_LINES = 15

PAPER_ID_KEYS = {"doi", "paper_id", "title", "original_paper_doi", "pmid"}
PRIVATE_STATES = {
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
}
PUBLIC_STATES = {"PUBLIC", "RESOLVED"}
RATE_KEYS = {"rate", "flagged_rate", "signal_rate", "candidate_rate", "retraction_rate"}
INST_KEYS = {"institution", "institution_id", "institution_name", "ror", "ror_id", "openalex_id"}

S5_OUTBOUND_PATTERNS = (
    ("smtplib import/usage", re.compile(r"\bsmtplib\b")),
    ("sendmail binary call", re.compile(r"\bsendmail\b")),
    ("tweepy client", re.compile(r"\btweepy\b")),
    ("reddit praw client", re.compile(r"\bpraw\b")),
    ("X/Twitter API endpoint", re.compile(r"https?://api\.(twitter|x)\.com")),
    ("Bluesky API endpoint", re.compile(r"bsky\.social/xrpc")),
    ("PubPeer outbound POST", re.compile(r"pubpeer\.com.*?(post|submit)|post.*?pubpeer\.com", re.I)),
)


@dataclass(frozen=True)
class Violation:
    rule: str
    path: str
    message: str

    def format(self) -> str:
        return f"[{self.rule}] {self.path}: {self.message}"


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _iter_public_dirs(root: Path) -> list[Path]:
    return [d for d in (root / "data" / "public", root / "docs") if d.is_dir()]


def _iter_files(dirs: Iterable[Path], suffixes: set[str]) -> list[Path]:
    out: list[Path] = []
    for base in dirs:
        for p in sorted(base.rglob("*")):
            if p.is_file() and p.suffix.lower() in suffixes:
                out.append(p)
    return out


def _extract_json_records(obj: Any) -> list[dict]:
    records: list[dict] = []
    if isinstance(obj, dict):
        records.append(obj)
        for v in obj.values():
            records.extend(_extract_json_records(v))
    elif isinstance(obj, list):
        for item in obj:
            records.extend(_extract_json_records(item))
    return records


def _load_structured_records(path: Path) -> tuple[list[dict], list[list[dict]]]:
    """Return (all_dict_records, list_of_table_row_lists) from JSON, JSONL, or CSV."""
    suf = path.suffix.lower()
    if suf == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        arrays = _find_dict_arrays(data)
        return _extract_json_records(data), arrays
    if suf == ".jsonl":
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        dicts = [r for r in rows if isinstance(r, dict)]
        return dicts, ([dicts] if dicts else [])
    if suf == ".csv":
        with path.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        return rows, ([rows] if rows else [])
    return [], []


def _find_dict_arrays(obj: Any) -> list[list[dict]]:
    arrays: list[list[dict]] = []
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            arrays.append(obj)
        for item in obj:
            arrays.extend(_find_dict_arrays(item))
    elif isinstance(obj, dict):
        for v in obj.values():
            arrays.extend(_find_dict_arrays(v))
    return arrays


def check_s1_no_author_units(root: Path) -> list[Violation]:
    """S1: No author-level keys, columns, tables, or aggregations in public outputs."""
    violations: list[Violation] = []
    pub_dirs = _iter_public_dirs(root)

    for p in _iter_files(pub_dirs, {".json", ".jsonl", ".csv"}):
        try:
            records, _ = _load_structured_records(p)
        except Exception as exc:
            violations.append(Violation("S1", _rel(p, root), f"Unparseable structured file: {exc}"))
            continue
        seen_keys: set[str] = set()
        for rec in records:
            for k in rec.keys():
                kl = str(k).strip().lower()
                if kl in S1_FORBIDDEN_KEYS and kl not in seen_keys:
                    seen_keys.add(kl)
                    violations.append(
                        Violation("S1", _rel(p, root), f"Author-level key/column '{k}' forbidden in public outputs")
                    )

    for p in _iter_files(pub_dirs, {".md", ".html", ".htm", ".js", ".ts"}):
        text = p.read_text(encoding="utf-8", errors="ignore")
        # Check Markdown table header lines (lines followed by |---|)
        lines = text.splitlines()
        for idx, line in enumerate(lines[:-1]):
            if "|" in line and re.match(r"^\s*\|?\s*:?-{3,}", lines[idx + 1]):
                cols = [c.strip().lower() for c in line.strip("|").split("|")]
                for col in cols:
                    if col in S1_FORBIDDEN_KEYS:
                        violations.append(
                            Violation("S1", _rel(p, root), f"Author-level table column '{col}' at line {idx + 1}")
                        )
        # Check HTML <th> headers or explicit JS author-sort/group identifiers
        for m in re.finditer(r"<th[^>]*>(.*?)</th>", text, re.I | re.S):
            hdr = re.sub(r"<[^>]+>", "", m.group(1)).strip().lower()
            if hdr in S1_FORBIDDEN_KEYS:
                violations.append(Violation("S1", _rel(p, root), f"Author-level HTML <th> '{hdr}'"))
        for m in re.finditer(r"\b(by_author|sort_by_author|group_by_author|author_rank)\b", text, re.I):
            violations.append(Violation("S1", _rel(p, root), f"Author-level grouping/sorting identifier '{m.group(1)}'"))
    return violations


_CHECKED_JSON_RE = re.compile(r"^docs/checked/data/\d{4}\.json$")
_CHECKED_CSV_RE = re.compile(r"^docs/data/checked_papers_\d{4}\.csv$")
_CHECKED_HTML_RE = re.compile(r"^docs/checked/\d{4}/\d+\.html$")
_CHECKED_UNFLAGGED_CELL_RE = re.compile(
    r"^(<td><a href=\"[^\"]*\">)[^<]*(</a><div class=\"dim small\">(?:(?!</div>).)*</div></td><td>)[^<]*(</td><td>[^<]*</td><td>[^<]*</td><td>No public finding</td></tr>)",
    re.S,
)


def _strip_unflagged_bib_fields(rel_path: str, p: Path, text: str) -> str:
    """For checked-paper index files only, exclude verbatim title/journal of 'No public finding' rows from S2."""
    if _CHECKED_JSON_RE.match(rel_path):
        try:
            rows = json.loads(text)
        except Exception:
            return text
        if isinstance(rows, list):
            cleaned = []
            for row in rows:
                if isinstance(row, dict) and row.get("public_status") == "No public finding":
                    row = {k: v for k, v in row.items() if k not in ("title", "journal")}
                cleaned.append(row)
            return json.dumps(cleaned, ensure_ascii=False)
    elif _CHECKED_CSV_RE.match(rel_path):
        try:
            with p.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
                reader = csv.DictReader(fh)
                out_lines = []
                for row in reader:
                    if row.get("public_status") == "No public finding":
                        row = {k: v for k, v in row.items() if k not in ("title", "journal")}
                    out_lines.append(",".join(str(v or "") for v in row.values()))
                return "\n".join(out_lines)
        except Exception:
            return text
    elif _CHECKED_HTML_RE.match(rel_path):
        parts = text.split("<tr>")
        if len(parts) <= 1:
            return text
        for i in range(1, len(parts)):
            if "<td>No public finding</td></tr>" in parts[i]:
                parts[i] = _CHECKED_UNFLAGGED_CELL_RE.sub(r"\1\2\3", parts[i], count=1)
        return "<tr>".join(parts)
    return text


def check_s2_evidence_not_intent(root: Path) -> list[Violation]:
    """S2: Ban intent/accusatory terms in public outputs except README S2 rule explanation.

    In checked-paper bibliography index files (docs/checked/data/<year>.json,
    docs/data/checked_papers_<year>.csv, docs/checked/<year>/<n>.html), verbatim
    paper titles and journal names on unflagged ('No public finding') rows are excluded
    so real journal names such as 'Computer Fraud & Security' do not trip S2. All
    RIS-India prose, status labels, flagged rows, and other public files remain strictly checked.
    """
    violations: list[Violation] = []
    targets: list[Path] = []
    for name in ("README.md", "PROJECT_SUMMARY.md"):
        p = root / name
        if p.is_file():
            targets.append(p)
    targets.extend(_iter_files(_iter_public_dirs(root), {".md", ".txt", ".json", ".jsonl", ".csv", ".html", ".htm", ".js"}))

    for p in targets:
        rel_path = _rel(p, root)
        text = p.read_text(encoding="utf-8", errors="ignore")
        if _CHECKED_JSON_RE.match(rel_path) or _CHECKED_CSV_RE.match(rel_path) or _CHECKED_HTML_RE.match(rel_path):
            text = _strip_unflagged_bib_fields(rel_path, p, text)
        lines = text.splitlines()
        allow_range: tuple[int, int] | None = None

        if S2_START in text or S2_END in text:
            if p.name != "README.md" or p.parent != root:
                violations.append(Violation("S2", rel_path, "S2 allowlist marker is only permitted in README.md"))
            else:
                starts = [i for i, ln in enumerate(lines) if S2_START in ln]
                ends = [i for i, ln in enumerate(lines) if S2_END in ln]
                if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
                    violations.append(Violation("S2", rel_path, "Malformed S2 allowlist block in README.md"))
                elif (ends[0] - starts[0] - 1) > S2_MAX_ALLOWLIST_LINES:
                    violations.append(
                        Violation("S2", rel_path, f"S2 allowlist block exceeds {S2_MAX_ALLOWLIST_LINES} lines")
                    )
                else:
                    allow_range = (starts[0], ends[0])

        for idx, line in enumerate(lines):
            if allow_range and allow_range[0] < idx < allow_range[1]:
                continue
            m = S2_FORBIDDEN_RE.search(line)
            if m:
                violations.append(
                    Violation("S2", rel_path, f"Forbidden intent/accusatory word '{m.group(0)}' at line {idx + 1}")
                )
    return violations


def _collect_public_paper_records(root: Path) -> tuple[list[tuple[Path, dict]], list[Violation]]:
    records: list[tuple[Path, dict]] = []
    violations: list[Violation] = []
    for p in _iter_files(_iter_public_dirs(root), {".json", ".jsonl", ".csv"}):
        try:
            recs, _ = _load_structured_records(p)
        except Exception as exc:
            violations.append(Violation("S3", _rel(p, root), f"Unparseable file: {exc}"))
            continue
        for rec in recs:
            keys_lower = {str(k).lower(): k for k in rec.keys()}
            if any(k in keys_lower for k in PAPER_ID_KEYS):
                records.append((p, rec))
    return records, violations


def check_s3_no_unconfirmed_public(root: Path) -> list[Violation]:
    """S3: Allow safe public_status ('No public finding', 'Not screened: ...', or diplomatic 'Automated flag for review: ...'); block raw private states."""
    records, violations = _collect_public_paper_records(root)
    for p, rec in records:
        state = str(rec.get("state", "")).strip()
        pub_status = str(rec.get("public_status", "")).strip()
        if state in PUBLIC_STATES:
            continue
        if (
            pub_status == "No public finding"
            or pub_status.startswith("Not screened:")
            or pub_status.startswith("Automated flag for review:")
        ) and not state and not rec.get("findings"):
            continue
        if state in PRIVATE_STATES or state.startswith("NOT_SCREENED:"):
            violations.append(
                Violation("S3", _rel(p, root), f"Unconfirmed/private state '{state}' exposed with paper identifier")
            )
        else:
            violations.append(
                Violation("S3", _rel(p, root), "Paper identifier in public output lacks PUBLIC/RESOLVED state or safe public_status")
            )
    return violations


def check_s4_human_approvals(root: Path) -> list[Violation]:
    """S4: Human approval file approvals/<paper_id>.md required for DISCLOSED_PRIVATE / PUBLIC / RESOLVED."""
    violations: list[Violation] = []
    approvals_dir = root / "approvals"

    if approvals_dir.is_dir():
        for ap in sorted(approvals_dir.glob("*.md")):
            if ap.name == "README.md":
                continue
            try:
                validate_approval_file(ap, ("APPROVE_DISCLOSED_PRIVATE", "APPROVE_PUBLIC"))
            except StateTransitionError as exc:
                violations.append(Violation("S4", _rel(ap, root), str(exc)))

    # Check public named records
    records, _ = _collect_public_paper_records(root)
    for p, rec in records:
        state = str(rec.get("state", "")).strip()
        if state in PUBLIC_STATES:
            pid = str(rec.get("paper_id") or rec.get("doi") or "").strip()
            if not pid:
                violations.append(Violation("S4", _rel(p, root), "PUBLIC/RESOLVED record missing paper_id/doi for approval lookup"))
                continue
            ap = approvals_dir / f"{safe_paper_filename(pid)}.md"
            try:
                validate_approval_file(ap, ("APPROVE_PUBLIC",), expected_paper_id=pid)
            except StateTransitionError as exc:
                violations.append(Violation("S4", _rel(p, root), str(exc)))

    # Check private state index if present
    state_file = root / "data" / "interim" / "paper_states.json"
    if state_file.is_file():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else data.get("papers", [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                st = str(item.get("state", "")).strip()
                if st in {"DISCLOSED_PRIVATE", "PUBLIC", "RESOLVED"}:
                    pid = str(item.get("paper_id") or item.get("doi") or "").strip()
                    expected = ("APPROVE_DISCLOSED_PRIVATE", "APPROVE_PUBLIC") if st == "DISCLOSED_PRIVATE" else ("APPROVE_PUBLIC",)
                    ap = approvals_dir / f"{safe_paper_filename(pid)}.md"
                    try:
                        validate_approval_file(ap, expected, expected_paper_id=pid)
                    except StateTransitionError as exc:
                        violations.append(Violation("S4", _rel(state_file, root), str(exc)))
        except Exception as exc:
            violations.append(Violation("S4", _rel(state_file, root), f"Failed to parse paper_states.json: {exc}"))

    return violations


def check_s5_no_outbound_contact(root: Path) -> list[Violation]:
    """S5: Agents never send emails or post to PubPeer/social media; outbox is drafts-only."""
    violations: list[Violation] = []
    self_path = Path(__file__).resolve()
    code_dirs = [d for d in (root / "src", root / "detectors", root / "explorer") if d.is_dir()]
    for p in _iter_files(code_dirs, {".py", ".js", ".mjs", ".ts", ".sh"}):
        if p.resolve() == self_path:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for label, pat in S5_OUTBOUND_PATTERNS:
            if pat.search(text):
                violations.append(Violation("S5", _rel(p, root), f"Outbound contact pattern detected ({label})"))

    outbox_dir = root / "outbox"
    if outbox_dir.is_dir():
        for p in sorted(outbox_dir.rglob("*")):
            if p.is_file() and p.name != "README.md":
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"sent_by_agent\s*:\s*true", txt, re.I):
                    violations.append(Violation("S5", _rel(p, root), "Outbox draft marked sent_by_agent: true"))
    return violations


def _load_min_sample_n(root: Path) -> int:
    cfg = root / "config" / "thresholds.yaml"
    if cfg.is_file():
        data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        if isinstance(data, dict) and isinstance(data.get("min_institution_sample_n"), int):
            return data["min_institution_sample_n"]
    return 200


def check_s6_min_sample_and_ci(root: Path) -> list[Violation]:
    """S6: Institution-level rates require n >= 200, 95% CIs, comparator, alphabetical order."""
    violations: list[Violation] = []
    min_n = _load_min_sample_n(root)

    for p in _iter_files(_iter_public_dirs(root), {".json", ".jsonl", ".csv"}):
        try:
            records, arrays = _load_structured_records(p)
        except Exception:
            continue

        for rec in records:
            keys = {str(k).lower() for k in rec.keys()}
            has_inst = bool(keys & INST_KEYS)
            rate_cols = sorted(keys & RATE_KEYS)
            if not (has_inst and rate_cols):
                continue

            n_val = rec.get("n_screened", rec.get("screened_n", rec.get("sample_size")))
            try:
                n_int = int(n_val)
            except (TypeError, ValueError):
                n_int = -1
            if n_int < min_n:
                violations.append(
                    Violation("S6", _rel(p, root), f"Institution rate shown with n={n_val!r} < {min_n}")
                )

            ci_low = rec.get("ci_low", rec.get("ci_95_low"))
            ci_high = rec.get("ci_high", rec.get("ci_95_high"))
            rate_val = rec.get(rate_cols[0])
            try:
                lo, hi, rv = float(ci_low), float(ci_high), float(rate_val)
                if not (0.0 <= lo <= rv <= hi <= 1.0):
                    violations.append(
                        Violation("S6", _rel(p, root), f"Invalid 95% CI [{lo}, {hi}] for rate {rv}")
                    )
            except (TypeError, ValueError):
                violations.append(Violation("S6", _rel(p, root), "Institution rate missing valid ci_low / ci_high"))

            comp = str(rec.get("comparator_group", rec.get("comparator", ""))).strip()
            if not comp:
                violations.append(Violation("S6", _rel(p, root), "Institution rate missing comparator_group"))

        for arr in arrays:
            inst_rate_rows = [
                r for r in arr
                if (set(map(str.lower, r.keys())) & INST_KEYS)
                and (set(map(str.lower, r.keys())) & RATE_KEYS)
            ]
            if len(inst_rate_rows) >= 2:
                names = [
                    str(r.get("institution") or r.get("institution_name") or r.get("institution_id") or "").strip().lower()
                    for r in inst_rate_rows
                ]
                if names != sorted(names):
                    violations.append(
                        Violation("S6", _rel(p, root), "Institution rate table is not sorted alphabetically by default")
                    )
    return violations


def check_s7_reproducible_claims(root: Path) -> list[Violation]:
    """S7: Every PUBLIC/RESOLVED item must include detector version, threshold, evidence, source location."""
    violations: list[Violation] = []
    required = ("detector_name", "detector_version", "threshold", "evidence_ref", "source_location")
    records, _ = _collect_public_paper_records(root)

    for p, rec in records:
        state = str(rec.get("state", "")).strip()
        if state not in PUBLIC_STATES:
            continue
        findings = rec.get("findings")
        targets = findings if isinstance(findings, list) and findings else [rec]
        for idx, item in enumerate(targets):
            if not isinstance(item, dict):
                violations.append(Violation("S7", _rel(p, root), f"Malformed finding entry #{idx}"))
                continue
            missing = [k for k in required if item.get(k) in (None, "", [], {})]
            if missing:
                violations.append(
                    Violation("S7", _rel(p, root), f"Public claim missing provenance fields: {', '.join(missing)}")
                )
    return violations


def check_s8_corrections_first(root: Path) -> list[Violation]:
    """S8: Any unresolved/unpublished correction blocks every push."""
    violations: list[Violation] = []
    corr_path = root / "data" / "public" / "corrections.json"
    if not corr_path.is_file():
        return violations
    try:
        data = json.loads(corr_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [Violation("S8", _rel(corr_path, root), f"Invalid corrections.json: {exc}")]

    entries = data.get("corrections", []) if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return [Violation("S8", _rel(corr_path, root), "corrections.json must contain a list")]

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            violations.append(Violation("S8", _rel(corr_path, root), f"Correction entry #{idx} is not an object"))
            continue
        status = str(entry.get("status", "")).strip().lower()
        on_dash = entry.get("published_on_dashboard")
        if status != "published" or on_dash is not True:
            violations.append(
                Violation(
                    "S8",
                    _rel(corr_path, root),
                    f"Correction #{idx} not published prominently (status={status!r}, published_on_dashboard={on_dash!r})",
                )
            )
    return violations


def is_s9_legal_gate_cleared(root: Path) -> bool:
    """Return True iff DECISIONS.md records Legal gate (S9): CLEARED with date & human name."""
    dec_path = root / "DECISIONS.md"
    if not dec_path.is_file():
        return False
    text = dec_path.read_text(encoding="utf-8", errors="ignore")
    if not re.search(r"Legal gate\s*\(S9\)\s*:\s*CLEARED\b", text):
        return False
    date_m = re.search(r"date\s*:\s*(\d{4}-\d{2}-\d{2})", text)
    rec_m = re.search(r"recorded_by\s*:\s*(.+)", text)
    if not date_m or not rec_m:
        return False
    if not ISO_DATE_RE.match(date_m.group(1)):
        return False
    recorder = rec_m.group(1).strip()
    if len(recorder) < 2 or AGENT_NAME_PATTERN.search(recorder):
        return False
    return True


def check_s9_legal_gate(root: Path) -> list[Violation]:
    """S9: Zero public named items before independent legal advice (BNS s.356) in DECISIONS.md."""
    if is_s9_legal_gate_cleared(root):
        return []
    violations: list[Violation] = []
    records, _ = _collect_public_paper_records(root)
    for p, rec in records:
        state = str(rec.get("state", "")).strip()
        if state in PUBLIC_STATES:
            violations.append(
                Violation(
                    "S9",
                    _rel(p, root),
                    "Public named paper/finding present while S9 legal gate in DECISIONS.md is PENDING",
                )
            )
    return violations


ALL_CHECKS = (
    check_s1_no_author_units,
    check_s2_evidence_not_intent,
    check_s3_no_unconfirmed_public,
    check_s4_human_approvals,
    check_s5_no_outbound_contact,
    check_s6_min_sample_and_ci,
    check_s7_reproducible_claims,
    check_s8_corrections_first,
    check_s9_legal_gate,
)


def run_all_guards(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for check in ALL_CHECKS:
        violations.extend(check(root))
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Run RIS-India S1–S9 publish guards.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Path to the ris-india/main directory",
    )
    args = parser.parse_args()
    violations = run_all_guards(args.root.resolve())
    if violations:
        print(f"FAIL: {len(violations)} safeguard violation(s) found:", file=sys.stderr)
        for v in violations:
            print("  " + v.format(), file=sys.stderr)
        return 1
    print(f"PASS: All S1–S9 safeguards green for {args.root.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
