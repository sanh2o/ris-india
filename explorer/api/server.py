#!/usr/bin/env python3
"""RIS-India Live Tracking & Integrity Explorer API Server.

Modeled on IndianCinemaArchive's live telemetry observatory (/api/pulse +
short-TTL cached read-only SQLite queries + SSE live stream), designed for
RIS-India's funnel, safeguards S1–S9, L0–L3 drill-down, 50-institution
pre-registered frame, and Retraction Watch India baseline.

Owner-only backend, bound to 127.0.0.1:8781 and reached through a private proxy.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import mimetypes
import shutil
import sqlite3
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

MAIN_DIR = Path(__file__).resolve().parents[2]
SRC_DIR = MAIN_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from guards.publish_guard import is_s9_legal_gate_cleared, run_all_guards  # noqa: E402
from pipeline.tracker_db import DEFAULT_DB_PATH, bootstrap_default_db  # noqa: E402

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from issues import IssueStore  # noqa: E402
import triage_store  # noqa: E402

WEB_DIR = MAIN_DIR / "explorer" / "web"

ALLOWED_PAPER_SORTS = {
    "updated_at": "updated_at",
    "year": "year",
    "tier": "tier",
    "institution_name": "institution_name",
    "field_profile": "field_profile",
    "state": "state",
    "findings_count": "findings_count",
    "max_score_ratio": "max_score_ratio",
    "title": "title",
    "paper_id": "paper_id",
}

ALLOWED_FINDING_SORTS = {
    "created_at": "f.created_at",
    "finding_type": "f.finding_type",
    "tier": "f.tier",
    "score": "f.score",
    "threshold": "f.threshold",
    "detector_name": "f.detector_name",
    "review_state": "f.review_state",
    "paper_id": "f.paper_id",
}

FINDING_TYPE_TO_VIEWER = {
    "image": "image_duplication_viewer",
    "spectra": "spectra_reuse_viewer",
    "statistic": "statistical_impossibility_viewer",
    "text": "text_overlap_viewer",
    "citation": "citation_mismatch_viewer",
    "registration": "ctri_registration_viewer",
}

AUTHOR_FORBIDDEN_PARAMS = {"author", "authors", "author_id", "author_name", "sort_by_author", "group_by_author"}


class TTLCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}

    def get_or_build(self, key: str, ttl_s: float, builder: Callable[[], Any]) -> Any:
        now = time.time()
        with self._lock:
            hit = self._store.get(key)
            if hit and now - hit[0] < ttl_s:
                return hit[1]
        val = builder()
        with self._lock:
            self._store[key] = (now, val)
        return val


class ExplorerContext:
    def __init__(
        self,
        main_dir: Path = MAIN_DIR,
        db_path: Path = DEFAULT_DB_PATH,
        web_dir: Path = WEB_DIR,
        port: int = 8781,
        issues_db: Optional[Path] = None,
    ) -> None:
        self.main_dir = main_dir.resolve()
        self.db_path = db_path.resolve()
        self.web_dir = web_dir.resolve()
        self.port = port
        self.cache = TTLCache()
        bootstrap_default_db(self.db_path)
        self.issues = IssueStore(issues_db or self.main_dir / "data" / "interim" / "rw_issues.db", self.db_path)

    def ro_conn(self) -> sqlite3.Connection:
        uri = f"file:{self.db_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _read_spend(self) -> dict[str, Any]:
        spend_csv = self.main_dir / "logs" / "spend.csv"
        month_prefix = datetime.now(timezone.utc).strftime("%Y-%m")
        month_usd = Decimal("0")
        total_tokens = 0
        calls_month = 0
        if spend_csv.is_file():
            with spend_csv.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    ts = (row.get("timestamp") or "").strip()
                    if ts.startswith(month_prefix):
                        calls_month += 1
                        c = (row.get("cost_usd") or "0").strip()
                        if c:
                            month_usd += Decimal(c)
                        t_in = int((row.get("input_tokens") or 0) or 0)
                        t_out = int((row.get("output_tokens") or 0) or 0)
                        total_tokens += t_in + t_out
        return {
            "month": month_prefix,
            "spent_usd": float(month_usd),
            "cap_usd": 10.0,
            "tokens_month": total_tokens,
            "calls_month": calls_month,
        }

    def _read_governance(self) -> dict[str, Any]:
        thresholds_p = self.main_dir / "config" / "thresholds.yaml"
        tiers_p = self.main_dir / "config" / "tiers.yaml"
        corr_p = self.main_dir / "data" / "public" / "corrections.json"
        approvals_d = self.main_dir / "approvals"
        outbox_d = self.main_dir / "outbox"

        thresholds = yaml.safe_load(thresholds_p.read_text(encoding="utf-8")) if thresholds_p.is_file() else {}
        tiers_doc = yaml.safe_load(tiers_p.read_text(encoding="utf-8")) if tiers_p.is_file() else {}
        corr_doc = json.loads(corr_p.read_text(encoding="utf-8")) if corr_p.is_file() else {"corrections": []}
        corrections = corr_doc.get("corrections", []) if isinstance(corr_doc, dict) else []
        pending_corr = sum(
            1 for c in corrections
            if isinstance(c, dict) and (c.get("status") != "published" or c.get("published_on_dashboard") is not True)
        )
        approvals_cnt = sum(1 for p in approvals_d.glob("*.md") if p.name != "README.md") if approvals_d.is_dir() else 0
        outbox_cnt = sum(1 for p in outbox_d.iterdir() if p.is_file() and p.name != "README.md") if outbox_d.is_dir() else 0

        guards_info = self.cache.get_or_build(
            "guards",
            30.0,
            lambda: [v.format() for v in run_all_guards(self.main_dir)],
        )
        inst_list = tiers_doc.get("institutions", []) if isinstance(tiers_doc, dict) else []
        oa_resolved = sum(1 for r in inst_list if str(r.get("openalex_id", "")).startswith("I"))

        return {
            "legal_gate_s9": "CLEARED" if is_s9_legal_gate_cleared(self.main_dir) else "PENDING",
            "guards_ok": len(guards_info) == 0,
            "guard_violations": guards_info,
            "prereg_frozen": bool((thresholds or {}).get("frozen", False)),
            "min_institution_sample_n": int((thresholds or {}).get("min_institution_sample_n", 200)),
            "disclosure_wait_days": int((thresholds or {}).get("disclosure_wait_days", 60)),
            "tiers_status": (tiers_doc or {}).get("status", "draft"),
            "institutions_total": len(inst_list),
            "institutions_openalex_resolved": oa_resolved,
            "approvals_count": approvals_cnt,
            "outbox_drafts_count": outbox_cnt,
            "corrections_total": len(corrections),
            "pending_corrections": pending_corr,
        }

    def _read_rw_baseline(self) -> dict[str, Any]:
        p = self.main_dir / "data" / "public" / "retraction_watch_india_baseline.json"
        if not p.is_file():
            return {}
        return json.loads(p.read_text(encoding="utf-8"))

    def build_pulse(self) -> dict[str, Any]:
        def _build() -> dict[str, Any]:
            conn = self.ro_conn()
            try:
                state_rows = conn.execute(
                    "SELECT state, COUNT(*) AS c FROM papers GROUP BY state"
                ).fetchall()
                counts_by_state = {r["state"]: r["c"] for r in state_rows}

                total_sampled = sum(counts_by_state.values())
                not_screened = sum(v for k, v in counts_by_state.items() if k.startswith("NOT_SCREENED:"))
                queued_fetched = counts_by_state.get("QUEUED", 0) + counts_by_state.get("FETCHED", 0)
                screened = max(0, total_sampled - not_screened - queued_fetched)

                no_signal = counts_by_state.get("NO_SIGNAL", 0)
                candidates = (
                    counts_by_state.get("CANDIDATE", 0)
                    + counts_by_state.get("AGENT_TRIAGED", 0)
                    + counts_by_state.get("HUMAN_REVIEWED", 0)
                )
                dismissed = counts_by_state.get("DISMISSED", 0)
                confirmed = counts_by_state.get("EXTERNAL_REVIEWED", 0)
                disclosed = counts_by_state.get("DISCLOSED_PRIVATE", 0)
                public_n = counts_by_state.get("PUBLIC", 0)
                resolved = counts_by_state.get("RESOLVED", 0)

                screened_1h = conn.execute(
                    "SELECT COUNT(*) FROM papers WHERE screened_at != '' AND screened_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 hour')"
                ).fetchone()[0]
                screened_24h = conn.execute(
                    "SELECT COUNT(*) FROM papers WHERE screened_at != '' AND screened_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-24 hours')"
                ).fetchone()[0]
                events_1h = conn.execute(
                    "SELECT COUNT(*) FROM pipeline_events WHERE ts >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 hour')"
                ).fetchone()[0]
                errors_24h = conn.execute(
                    "SELECT COUNT(*) FROM pipeline_events WHERE level='error' AND ts >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-24 hours')"
                ).fetchone()[0]
                findings_total = conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0]

                active_batch_row = conn.execute(
                    "SELECT * FROM batches ORDER BY updated_at DESC LIMIT 1"
                ).fetchone()
                active_batch = dict(active_batch_row) if active_batch_row else None

                recent_events = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, ts, event_type, batch_label, tier, institution_name, field_profile, paper_id, state, detail, level "
                        "FROM pipeline_events ORDER BY id DESC LIMIT 30"
                    ).fetchall()
                ]
            finally:
                conn.close()

            gov = self._read_governance()
            budget = self._read_spend()
            rw = self.cache.get_or_build("rw_json", 30.0, self._read_rw_baseline)
            disk = shutil.disk_usage(str(self.main_dir))
            disk_free_gb = round(disk.free / (1024 ** 3), 1)

            gate = "G0"
            if total_sampled > 0 and gov["prereg_frozen"]:
                gate = "G2"
            elif gov["prereg_frozen"]:
                gate = "G1"

            guard_badge = "Guards PASS" if gov["guards_ok"] else f"Guards FAIL ({len(gov['guard_violations'])})"
            rw_in = rw.get("total_india_records", 0)
            frontdoor_summary = (
                f"{gate} · {screened:,} screened · {gov['institutions_total']} insts · "
                f"RW India {rw_in:,} · {guard_badge} · ${budget['spent_usd']:.2f}/${budget['cap_usd']:.0f}"
            )

            return {
                "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "gate": gate,
                "counts_by_state": counts_by_state,
                "funnel": {
                    "sampled": total_sampled,
                    "screened": screened,
                    "no_signal": no_signal,
                    "candidates": candidates,
                    "dismissed": dismissed,
                    "confirmed": confirmed,
                    "disclosed": disclosed,
                    "public": public_n,
                    "resolved": resolved,
                    "not_screened": not_screened,
                    "findings_total": findings_total,
                },
                "throughput": {
                    "screened_1h": screened_1h,
                    "screened_24h": screened_24h,
                    "events_1h": events_1h,
                    "errors_24h": errors_24h,
                },
                "active_batch": active_batch,
                "recent_events": recent_events,
                "governance": gov,
                "budget": budget,
                "disk_free_gb": disk_free_gb,
                "disk_floor_gb": 50.0,
                "rw_summary": {
                    "total_global_records": rw.get("total_global_records", 0),
                    "total_india_records": rw_in,
                    "india_share_pct": rw.get("india_share_pct", 0.0),
                    "validation_family_sizes": rw.get("validation_family_sizes", {}),
                },
                "frontdoor_summary": frontdoor_summary,
            }

        return self.cache.get_or_build("pulse", 3.0, _build)

    def build_baseline(self) -> dict[str, Any]:
        def _build() -> dict[str, Any]:
            rw = self._read_rw_baseline()
            tiers_p = self.main_dir / "config" / "tiers.yaml"
            tiers_doc = yaml.safe_load(tiers_p.read_text(encoding="utf-8")) if tiers_p.is_file() else {}
            thresholds_p = self.main_dir / "config" / "thresholds.yaml"
            thresholds = yaml.safe_load(thresholds_p.read_text(encoding="utf-8")) if thresholds_p.is_file() else {}
            min_n = int((thresholds or {}).get("min_institution_sample_n", 200))

            conn = self.ro_conn()
            try:
                inst_counts = {
                    r["institution_name"]: {
                        "sampled": r["sampled"],
                        "screened": r["screened"],
                        "no_signal": r["no_signal"],
                        "public_findings": r["public_findings"],
                    }
                    for r in conn.execute(
                        """
                        SELECT institution_name,
                               COUNT(*) AS sampled,
                               SUM(CASE WHEN state NOT IN ('QUEUED','FETCHED') AND state NOT LIKE 'NOT_SCREENED:%' THEN 1 ELSE 0 END) AS screened,
                               SUM(CASE WHEN state = 'NO_SIGNAL' THEN 1 ELSE 0 END) AS no_signal,
                               SUM(CASE WHEN state IN ('PUBLIC','RESOLVED') THEN 1 ELSE 0 END) AS public_findings
                        FROM papers
                        GROUP BY institution_name
                        """
                    ).fetchall()
                }
            finally:
                conn.close()

            # Alphabetical default order per S6
            institutions = []
            for inst in sorted(
                tiers_doc.get("institutions", []),
                key=lambda x: str(x.get("display_name", "")).lower(),
            ):
                name = inst.get("display_name", "")
                live = inst_counts.get(name, {"sampled": 0, "screened": 0, "no_signal": 0, "public_findings": 0})
                n_scr = live["screened"]
                institutions.append(
                    {
                        "display_name": name,
                        "tier": inst.get("tier"),
                        "group": inst.get("group"),
                        "founded_or_deemed_year": inst.get("founded_or_deemed_year"),
                        "ror_id": inst.get("ror_id"),
                        "openalex_id": inst.get("openalex_id"),
                        "domain": (inst.get("domains") or [""])[0],
                        "sampled": live["sampled"],
                        "n_screened": n_scr,
                        "no_signal": live["no_signal"],
                        "rate": None if n_scr < min_n else round(live["public_findings"] / n_scr, 4),
                        "rate_suppressed_reason": f"n < {min_n} (S6)" if n_scr < min_n else None,
                    }
                )

            return {
                "retraction_watch_baseline": rw,
                "min_institution_sample_n": min_n,
                "institutions_alphabetical": institutions,
            }

        return self.cache.get_or_build("baseline", 15.0, _build)

    def query_papers(self, params: dict[str, list[str]]) -> dict[str, Any]:
        for k in params:
            if k.lower() in AUTHOR_FORBIDDEN_PARAMS:
                raise ValueError("Author-level filtering/sorting is forbidden by Safeguard S1")
        sort_req = (params.get("sort") or ["updated_at"])[0]
        if sort_req.lower() in AUTHOR_FORBIDDEN_PARAMS:
            raise ValueError("Author-level sorting is forbidden by Safeguard S1")
        sort_col = ALLOWED_PAPER_SORTS.get(sort_req, "updated_at")
        order = "ASC" if (params.get("order") or ["desc"])[0].lower() == "asc" else "DESC"

        clauses = []
        args: list[Any] = []
        for field_key, col in (("tier", "tier"), ("field_profile", "field_profile"), ("state", "state"), ("institution", "institution_name")):
            val = (params.get(field_key) or [""])[0].strip()
            if val:
                clauses.append(f"{col} = ?")
                args.append(val)

        q = (params.get("q") or [""])[0].strip()
        if q:
            like = f"%{q}%"
            clauses.append("(title LIKE ? OR doi LIKE ? OR venue LIKE ? OR paper_id LIKE ?)")
            args.extend([like, like, like, like])

        year_min = (params.get("year_min") or [""])[0].strip()
        if year_min.isdigit():
            clauses.append("year >= ?")
            args.append(int(year_min))
        year_max = (params.get("year_max") or [""])[0].strip()
        if year_max.isdigit():
            clauses.append("year <= ?")
            args.append(int(year_max))

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        limit = min(max(int((params.get("limit") or ["100"])[0]), 1), 1000)
        offset = max(int((params.get("offset") or ["0"])[0]), 0)

        conn = self.ro_conn()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM papers {where}", args).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT paper_id, doi, title, year, venue, institution_name, ror_id, openalex_id,
                       tier, field_profile, state, detectors_run_json, highest_signal_tier,
                       findings_count, max_score_ratio, oa_source, screened_at,
                       detector_versions_json, coverage_flags_json, updated_at
                FROM papers {where}
                ORDER BY {sort_col} {order}, paper_id ASC
                LIMIT ? OFFSET ?
                """,
                args + [limit, offset],
            ).fetchall()
        finally:
            conn.close()

        items = []
        for r in rows:
            d = dict(r)
            d["detectors_run"] = json.loads(d.pop("detectors_run_json") or "[]")
            d["detector_versions"] = json.loads(d.pop("detector_versions_json") or "{}")
            d["coverage_flags"] = json.loads(d.pop("coverage_flags_json") or "[]")
            d["l1_url"] = f"api/paper/{urllib.parse.quote(d['paper_id'], safe='')}"
            items.append(d)

        return {"total": total, "limit": limit, "offset": offset, "items": items}

    def query_findings(self, params: dict[str, list[str]]) -> dict[str, Any]:
        for k in params:
            if k.lower() in AUTHOR_FORBIDDEN_PARAMS:
                raise ValueError("Author-level filtering/sorting is forbidden by Safeguard S1")
        sort_req = (params.get("sort") or ["created_at"])[0]
        sort_col = ALLOWED_FINDING_SORTS.get(sort_req, "f.created_at")
        order = "ASC" if (params.get("order") or ["desc"])[0].lower() == "asc" else "DESC"

        clauses = []
        args: list[Any] = []
        for field_key, col in (
            ("finding_type", "f.finding_type"),
            ("tier", "f.tier"),
            ("detector_name", "f.detector_name"),
            ("review_state", "f.review_state"),
            ("paper_tier", "p.tier"),
            ("field_profile", "p.field_profile"),
        ):
            val = (params.get(field_key) or [""])[0].strip()
            if val:
                clauses.append(f"{col} = ?")
                args.append(val)

        q = (params.get("q") or [""])[0].strip()
        if q:
            like = f"%{q}%"
            clauses.append("(f.finding_id LIKE ? OR f.paper_id LIKE ? OR f.location LIKE ? OR p.title LIKE ? OR p.doi LIKE ?)")
            args.extend([like, like, like, like, like])

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        limit = min(max(int((params.get("limit") or ["100"])[0]), 1), 1000)
        offset = max(int((params.get("offset") or ["0"])[0]), 0)

        conn = self.ro_conn()
        try:
            total = conn.execute(
                f"SELECT COUNT(*) FROM findings f LEFT JOIN papers p ON p.paper_id = f.paper_id {where}",
                args,
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT f.finding_id, f.paper_id, f.finding_type, f.detector_name, f.detector_version,
                       f.tier, f.score, f.threshold, f.location, f.review_state, f.created_at,
                       p.doi, p.title, p.institution_name, p.field_profile, p.tier AS paper_tier
                FROM findings f
                LEFT JOIN papers p ON p.paper_id = f.paper_id
                {where}
                ORDER BY {sort_col} {order}, f.finding_id ASC
                LIMIT ? OFFSET ?
                """,
                args + [limit, offset],
            ).fetchall()
        finally:
            conn.close()

        items = []
        for r in rows:
            d = dict(r)
            d["viewer"] = FINDING_TYPE_TO_VIEWER.get(d["finding_type"], "generic_viewer")
            d["l2_url"] = f"api/finding/{urllib.parse.quote(d['finding_id'], safe='')}"
            items.append(d)

        return {"total": total, "limit": limit, "offset": offset, "items": items}

    def get_paper_detail(self, paper_id: str) -> Optional[dict[str, Any]]:
        conn = self.ro_conn()
        try:
            row = conn.execute("SELECT * FROM papers WHERE paper_id = ?", (paper_id,)).fetchone()
            if not row:
                return None
            p = dict(row)
            p["detectors_run"] = json.loads(p.pop("detectors_run_json") or "[]")
            p["detector_versions"] = json.loads(p.pop("detector_versions_json") or "{}")
            p["coverage_flags"] = json.loads(p.pop("coverage_flags_json") or "[]")
            findings = [
                {
                    **dict(f),
                    "viewer": FINDING_TYPE_TO_VIEWER.get(f["finding_type"], "generic_viewer"),
                    "l2_url": f"api/finding/{urllib.parse.quote(f['finding_id'], safe='')}",
                    "l3_url": f"api/finding/{urllib.parse.quote(f['finding_id'], safe='')}#l3-source",
                    "evidence": json.loads(f["evidence_json"] or "{}"),
                    "source_context": json.loads(f["source_context_json"] or "{}"),
                }
                for f in conn.execute(
                    "SELECT * FROM findings WHERE paper_id = ? ORDER BY tier ASC, finding_id ASC",
                    (paper_id,),
                ).fetchall()
            ]
            for f in findings:
                f.pop("evidence_json", None)
                f.pop("source_context_json", None)
            timeline = [
                dict(ev)
                for ev in conn.execute(
                    "SELECT ts, event_type, state, detail, level FROM pipeline_events WHERE paper_id = ? ORDER BY id ASC",
                    (paper_id,),
                ).fetchall()
            ]
        finally:
            conn.close()
        return {"level": "L1", "paper": p, "findings": findings, "timeline": timeline}

    def get_finding_detail(self, finding_id: str) -> Optional[dict[str, Any]]:
        conn = self.ro_conn()
        try:
            row = conn.execute("SELECT * FROM findings WHERE finding_id = ?", (finding_id,)).fetchone()
            if not row:
                return None
            f = dict(row)
            f["evidence"] = json.loads(f.pop("evidence_json") or "{}")
            f["source_context"] = json.loads(f.pop("source_context_json") or "{}")
            f["viewer"] = FINDING_TYPE_TO_VIEWER.get(f["finding_type"], "generic_viewer")
            paper_row = conn.execute(
                "SELECT paper_id, doi, title, year, venue, institution_name, tier, field_profile, state, oa_source FROM papers WHERE paper_id = ?",
                (f["paper_id"],),
            ).fetchone()
            paper = dict(paper_row) if paper_row else None
        finally:
            conn.close()
        return {
            "level": "L2_L3",
            "finding": f,
            "paper": paper,
            "l3_source_context": f["source_context"],
        }


def _to_csv_bytes(items: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    if not items:
        return b""
    cols = [k for k in items[0].keys() if k not in ("l1_url", "l2_url", "l3_url")]
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in items:
        flat = {
            k: json.dumps(v) if isinstance(v, (list, dict)) else v
            for k, v in row.items()
        }
        writer.writerow(flat)
    return buf.getvalue().encode("utf-8")


def make_handler(ctx: ExplorerContext) -> type[BaseHTTPRequestHandler]:
    class ExplorerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes, extra_headers: Optional[dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

        def _serve_static(self, rel_path: str) -> None:
            target = (ctx.web_dir / rel_path).resolve()
            if target != ctx.web_dir and not str(target).startswith(str(ctx.web_dir) + "/"):
                self._send_bytes(403, "text/plain; charset=utf-8", b"Forbidden")
                return
            if not target.is_file():
                self._send_bytes(404, "text/plain; charset=utf-8", b"Not found")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            self._send_bytes(200, f"{ctype or 'application/octet-stream'}; charset=utf-8", target.read_bytes())

        def _handle_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                while True:
                    payload = json.dumps(ctx.build_pulse())
                    msg = f"event: pulse\ndata: {payload}\n\n".encode("utf-8")
                    self.wfile.write(msg)
                    self.wfile.flush()
                    time.sleep(3.0)
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/triage/review":
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 8192)
                    body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                    res = triage_store.set_review(
                        str(body.get("item_key") or ""),
                        str(body.get("verdict") or ""),
                        str(body.get("note") or ""),
                    )
                    self._send_json(res)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                except Exception as exc:
                    self._send_json({"error": f"Internal error: {exc}"}, status=500)
            else:
                self._send_json({"error": "Not found"}, status=404)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            params = urllib.parse.parse_qs(parsed.query)

            try:
                if path == "/api/health":
                    pulse = ctx.build_pulse()
                    self._send_json(
                        {
                            "ok": True,
                            "gate": pulse["gate"],
                            "port": ctx.port,
                            "legal_gate_s9": pulse["governance"]["legal_gate_s9"],
                            "guards_ok": pulse["governance"]["guards_ok"],
                            "summary": pulse["frontdoor_summary"],
                        }
                    )
                elif path == "/api/pulse":
                    self._send_json(ctx.build_pulse())
                elif path == "/api/stream":
                    self._handle_sse()
                elif path == "/api/baseline":
                    self._send_json(ctx.build_baseline())
                elif path == "/api/issues":
                    for k in (*params, *(params.get("sort") or [])):
                        if k.lower() in AUTHOR_FORBIDDEN_PARAMS:
                            raise ValueError("Author-level filtering/sorting is forbidden by Safeguard S1")
                    res = ctx.issues.query(params)
                    if (params.get("format") or [""])[0].lower() == "csv":
                        self._send_bytes(200, "text/csv; charset=utf-8", _to_csv_bytes(res["items"]),
                                         {"Content-Disposition": 'attachment; filename="ris_issues.csv"'})
                    else:
                        self._send_json(res)
                elif path == "/api/method":
                    self._send_json(ctx.issues.method())
                elif path == "/api/triage":
                    revs = triage_store.get_reviews()
                    only_th = (params.get("within_thumbs_only") or ["0"])[0] == "1"
                    lim = min(max(int((params.get("limit") or ["250"])[0] or 250), 1), 1000)
                    fld = (params.get("field") or [""])[0].strip()
                    self._send_json(
                        {
                            "progress": triage_store.progress_summary(),
                            "shortlist": triage_store.load_shortlist(revs),
                            "within": triage_store.load_within_figures(ctx.db_path, revs, limit=lim, only_with_thumb=only_th, field=fld),
                            "cross": triage_store.load_cross_figures(ctx.db_path, revs, limit=lim),
                        }
                    )
                elif path.startswith("/api/triage/thumb/"):
                    parts = path[len("/api/triage/thumb/"):].split("/", 1)
                    if len(parts) != 2:
                        self._send_bytes(404, "text/plain; charset=utf-8", b"Not found")
                    else:
                        kind, fname = parts[0], urllib.parse.unquote(parts[1])
                        thumb = triage_store.resolve_thumb(kind, fname)
                        if thumb is None:
                            self._send_bytes(404, "text/plain; charset=utf-8", b"Not found")
                        else:
                            self._send_bytes(200, "image/jpeg", thumb.read_bytes(), {"Cache-Control": "private, max-age=3600"})
                elif path.startswith(("/api/issue/", "/api/text/")):
                    fn, _, key = path[len("/api/"):].partition("/")
                    key = urllib.parse.unquote(key)
                    found = ctx.issues.detail(key) if fn == "issue" else ctx.issues.text(key)
                    self._send_json(found or {"error": "Not found"}, status=200 if found else 404)
                elif path == "/api/papers":
                    res = ctx.query_papers(params)
                    if (params.get("format") or [""])[0].lower() == "csv":
                        self._send_bytes(
                            200,
                            "text/csv; charset=utf-8",
                            _to_csv_bytes(res["items"]),
                            {"Content-Disposition": 'attachment; filename="ris_papers.csv"'},
                        )
                    else:
                        self._send_json(res)
                elif path == "/api/findings":
                    res = ctx.query_findings(params)
                    if (params.get("format") or [""])[0].lower() == "csv":
                        self._send_bytes(
                            200,
                            "text/csv; charset=utf-8",
                            _to_csv_bytes(res["items"]),
                            {"Content-Disposition": 'attachment; filename="ris_findings.csv"'},
                        )
                    else:
                        self._send_json(res)
                elif path.startswith("/api/paper/"):
                    pid = urllib.parse.unquote(path[len("/api/paper/") :])
                    detail = ctx.get_paper_detail(pid)
                    if detail is None:
                        self._send_json({"error": "Paper not found"}, status=404)
                    else:
                        self._send_json(detail)
                elif path.startswith("/api/finding/"):
                    fid = urllib.parse.unquote(path[len("/api/finding/") :])
                    detail = ctx.get_finding_detail(fid)
                    if detail is None:
                        self._send_json({"error": "Finding not found"}, status=404)
                    else:
                        self._send_json(detail)
                elif path in ("/", "/index.html"):
                    self._serve_static("index.html")
                elif path in ("/status", "/status.html"):
                    self._serve_static("status.html")
                elif path in ("/method", "/method.html"):
                    self._serve_static("method.html")
                elif path in ("/triage", "/triage.html"):
                    self._serve_static("triage.html")
                elif path in ("/styles.css", "/status.js", "/explorer.css", "/explorer.js", "/method.js"):
                    self._serve_static(path.lstrip("/"))
                else:
                    self._send_json({"error": "Not found"}, status=404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except Exception as exc:
                self._send_json({"error": f"Internal error: {exc}"}, status=500)

    return ExplorerHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8781,
    db_path: Path = DEFAULT_DB_PATH,
    main_dir: Path = MAIN_DIR,
    issues_db: Optional[Path] = None,
) -> ThreadingHTTPServer:
    ctx = ExplorerContext(main_dir=main_dir, db_path=db_path, web_dir=main_dir / "explorer" / "web", port=port, issues_db=issues_db)
    srv = ThreadingHTTPServer((host, port), make_handler(ctx))
    ctx.port = srv.server_address[1]
    return srv


def main() -> int:
    parser = argparse.ArgumentParser(description="RIS-India Live Tracking & Explorer API Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8781)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--main-dir", type=Path, default=MAIN_DIR)
    args = parser.parse_args()

    srv = create_server(host=args.host, port=args.port, db_path=args.db, main_dir=args.main_dir)
    print(f"RIS-India Explorer listening on http://{args.host}:{srv.server_address[1]}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
