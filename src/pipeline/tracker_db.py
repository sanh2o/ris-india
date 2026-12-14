#!/usr/bin/env python3
"""SQLite live state store for RIS-India pipeline & Integrity Explorer.

Stores paper states (strictly S1-compliant: zero author columns), findings,
live pipeline events, and batch progress in main/data/interim/ris_pipeline.db.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

MAIN_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = MAIN_DIR / "data" / "interim" / "ris_pipeline.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS papers (
    paper_id TEXT PRIMARY KEY,
    doi TEXT,
    title TEXT,
    year INTEGER,
    venue TEXT,
    institution_name TEXT,
    ror_id TEXT,
    openalex_id TEXT,
    tier TEXT,
    field_profile TEXT,
    state TEXT NOT NULL,
    detectors_run_json TEXT DEFAULT '[]',
    highest_signal_tier TEXT DEFAULT '',
    findings_count INTEGER DEFAULT 0,
    max_score_ratio REAL DEFAULT 0.0,
    oa_source TEXT DEFAULT '',
    screened_at TEXT DEFAULT '',
    detector_versions_json TEXT DEFAULT '{}',
    coverage_flags_json TEXT DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS findings (
    finding_id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    finding_type TEXT NOT NULL,
    detector_name TEXT NOT NULL,
    detector_version TEXT NOT NULL,
    tier TEXT NOT NULL,
    score REAL,
    threshold REAL,
    location TEXT DEFAULT '',
    review_state TEXT DEFAULT 'CANDIDATE',
    evidence_json TEXT DEFAULT '{}',
    source_context_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY(paper_id) REFERENCES papers(paper_id)
);

CREATE TABLE IF NOT EXISTS pipeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    event_type TEXT NOT NULL,
    batch_label TEXT DEFAULT '',
    tier TEXT DEFAULT '',
    institution_name TEXT DEFAULT '',
    field_profile TEXT DEFAULT '',
    paper_id TEXT DEFAULT '',
    state TEXT DEFAULT '',
    detail TEXT DEFAULT '',
    level TEXT DEFAULT 'info'
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    tier TEXT NOT NULL,
    institution_name TEXT NOT NULL,
    field_profile TEXT NOT NULL,
    status TEXT NOT NULL,
    total_target INTEGER DEFAULT 0,
    processed INTEGER DEFAULT 0,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_papers_state ON papers(state);
CREATE INDEX IF NOT EXISTS idx_papers_tier_field ON papers(tier, field_profile);
CREATE INDEX IF NOT EXISTS idx_papers_inst ON papers(institution_name);
CREATE INDEX IF NOT EXISTS idx_papers_updated ON papers(updated_at);
CREATE INDEX IF NOT EXISTS idx_findings_paper ON findings(paper_id);
CREATE INDEX IF NOT EXISTS idx_findings_type_tier ON findings(finding_type, tier);
CREATE INDEX IF NOT EXISTS idx_events_ts ON pipeline_events(ts DESC);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect_rw(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(db_path: Path = DEFAULT_DB_PATH) -> Path:
    conn = connect_rw(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def upsert_paper(
    conn: sqlite3.Connection,
    *,
    paper_id: str,
    doi: str = "",
    title: str = "",
    year: Optional[int] = None,
    venue: str = "",
    institution_name: str = "",
    ror_id: str = "",
    openalex_id: str = "",
    tier: str = "",
    field_profile: str = "",
    state: str = "QUEUED",
    detectors_run: Optional[list[str]] = None,
    highest_signal_tier: str = "",
    findings_count: int = 0,
    max_score_ratio: float = 0.0,
    oa_source: str = "",
    screened_at: str = "",
    detector_versions: Optional[dict[str, str]] = None,
    coverage_flags: Optional[list[str]] = None,
    updated_at: Optional[str] = None,
) -> None:
    ts = updated_at or utc_now_iso()
    conn.execute(
        """
        INSERT INTO papers (
            paper_id, doi, title, year, venue, institution_name, ror_id, openalex_id,
            tier, field_profile, state, detectors_run_json, highest_signal_tier,
            findings_count, max_score_ratio, oa_source, screened_at,
            detector_versions_json, coverage_flags_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(paper_id) DO UPDATE SET
            doi=excluded.doi,
            title=excluded.title,
            year=excluded.year,
            venue=excluded.venue,
            institution_name=excluded.institution_name,
            ror_id=excluded.ror_id,
            openalex_id=excluded.openalex_id,
            tier=excluded.tier,
            field_profile=excluded.field_profile,
            state=excluded.state,
            detectors_run_json=excluded.detectors_run_json,
            highest_signal_tier=excluded.highest_signal_tier,
            findings_count=excluded.findings_count,
            max_score_ratio=excluded.max_score_ratio,
            oa_source=excluded.oa_source,
            screened_at=excluded.screened_at,
            detector_versions_json=excluded.detector_versions_json,
            coverage_flags_json=excluded.coverage_flags_json,
            updated_at=excluded.updated_at
        """,
        (
            paper_id,
            doi,
            title,
            year,
            venue,
            institution_name,
            ror_id,
            openalex_id,
            tier,
            field_profile,
            state,
            json.dumps(detectors_run or []),
            highest_signal_tier,
            int(findings_count),
            float(max_score_ratio),
            oa_source,
            screened_at,
            json.dumps(detector_versions or {}),
            json.dumps(coverage_flags or []),
            ts,
        ),
    )


def add_finding(
    conn: sqlite3.Connection,
    *,
    finding_id: str,
    paper_id: str,
    finding_type: str,
    detector_name: str,
    detector_version: str,
    tier: str,
    score: Optional[float] = None,
    threshold: Optional[float] = None,
    location: str = "",
    review_state: str = "CANDIDATE",
    evidence: Optional[dict[str, Any]] = None,
    source_context: Optional[dict[str, Any]] = None,
    created_at: Optional[str] = None,
) -> None:
    ts = created_at or utc_now_iso()
    conn.execute(
        """
        INSERT INTO findings (
            finding_id, paper_id, finding_type, detector_name, detector_version,
            tier, score, threshold, location, review_state,
            evidence_json, source_context_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(finding_id) DO UPDATE SET
            finding_type=excluded.finding_type,
            detector_name=excluded.detector_name,
            detector_version=excluded.detector_version,
            tier=excluded.tier,
            score=excluded.score,
            threshold=excluded.threshold,
            location=excluded.location,
            review_state=excluded.review_state,
            evidence_json=excluded.evidence_json,
            source_context_json=excluded.source_context_json
        """,
        (
            finding_id,
            paper_id,
            finding_type,
            detector_name,
            detector_version,
            tier,
            score,
            threshold,
            location,
            review_state,
            json.dumps(evidence or {}),
            json.dumps(source_context or {}),
            ts,
        ),
    )


def log_event(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    detail: str,
    batch_label: str = "",
    tier: str = "",
    institution_name: str = "",
    field_profile: str = "",
    paper_id: str = "",
    state: str = "",
    level: str = "info",
    ts: Optional[str] = None,
) -> None:
    conn.execute(
        """
        INSERT INTO pipeline_events (
            ts, event_type, batch_label, tier, institution_name,
            field_profile, paper_id, state, detail, level
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ts or utc_now_iso(),
            event_type,
            batch_label,
            tier,
            institution_name,
            field_profile,
            paper_id,
            state,
            detail,
            level,
        ),
    )


def upsert_batch(
    conn: sqlite3.Connection,
    *,
    batch_id: str,
    tier: str,
    institution_name: str,
    field_profile: str,
    status: str,
    total_target: int,
    processed: int,
    started_at: Optional[str] = None,
    updated_at: Optional[str] = None,
) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO batches (
            batch_id, tier, institution_name, field_profile, status,
            total_target, processed, started_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(batch_id) DO UPDATE SET
            status=excluded.status,
            total_target=excluded.total_target,
            processed=excluded.processed,
            updated_at=excluded.updated_at
        """,
        (
            batch_id,
            tier,
            institution_name,
            field_profile,
            status,
            int(total_target),
            int(processed),
            started_at or now,
            updated_at or now,
        ),
    )


def bootstrap_default_db(db_path: Path = DEFAULT_DB_PATH) -> Path:
    init_db(db_path)
    conn = connect_rw(db_path)
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM pipeline_events").fetchone()[0]
        if cnt == 0:
            log_event(
                conn,
                event_type="gate_g0_initialized",
                batch_label="Gate G0 Setup",
                detail="Skeleton, S1–S9 guards, 50 ROR institutions, RW India baseline (6,889 records), and OpenRouter DeepSeek client ready",
                level="info",
            )
            conn.commit()
    finally:
        conn.close()
    return db_path


if __name__ == "__main__":
    p = bootstrap_default_db()
    print(f"Initialized tracker DB at {p}")
