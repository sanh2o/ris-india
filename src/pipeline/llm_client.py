#!/usr/bin/env python3
"""Cached, budget-capped OpenRouter DeepSeek client for RIS-India.

Follows ~/projects/Meta/LLM_DELEGATION.md:
  - Default model: deepseek/deepseek-v4.1-flash
  - Credential lookup: OPENROUTER_API_KEY env var, then ~/.config/openrouter.env
  - Offline by default: requires live=True (or --live CLI flag) on cache miss
  - SHA-256 request caching in main/data/interim/llm_cache/<sha256>.json
  - Monthly USD 10.00 cap enforced against main/logs/spend.csv under fcntl.flock
"""
from __future__ import annotations

import argparse
import csv
import fcntl
import threading
from contextlib import contextmanager
import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

import requests

DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MONTHLY_CAP_USD = Decimal("10.00")
MAX_INPUT_BYTES = 24000
DEFAULT_ENV_FILE = Path.home() / ".config" / "openrouter.env"
MAIN_DIR = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_DIR = MAIN_DIR / "data" / "interim" / "llm_cache"
DEFAULT_SPEND_CSV = MAIN_DIR / "logs" / "spend.csv"
SPEND_HEADER = [
    "timestamp",
    "session",
    "model",
    "task",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "cache_hit",
    "notes",
]


class LLMBudgetOrPolicyError(RuntimeError):
    """Raised on offline cache miss, missing key, budget cap, or API rejection."""


def load_openrouter_key(env_file: Path = DEFAULT_ENV_FILE) -> str:
    """Load OPENROUTER_API_KEY from env or ~/.config/openrouter.env without logging it."""
    val = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if val:
        return val
    if env_file.is_file():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "OPENROUTER_API_KEY":
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned
    raise LLMBudgetOrPolicyError(
        f"OPENROUTER_API_KEY not found in environment or {env_file}"
    )


def build_request_body(
    messages: list[dict[str, str]],
    model: str = DEFAULT_MODEL,
    temperature: float = 0.0,
    max_tokens: int = 512,
    json_object: bool = True,
    reasoning: Optional[bool] = None,
) -> dict[str, Any]:
    """Construct a canonical OpenRouter payload with data_collection=deny."""
    body: dict[str, Any] = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "provider": {"data_collection": "deny"},
        "messages": messages,
    }
    if json_object:
        body["response_format"] = {"type": "json_object"}
    if reasoning is not None:  # left out by default, so earlier cached requests keep their digests
        body["reasoning"] = {"enabled": reasoning}
    return body


def request_digest(body: dict[str, Any]) -> str:
    """Return canonical SHA-256 hex digest for a request payload."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ensure_spend_csv(spend_csv: Path) -> None:
    spend_csv.parent.mkdir(parents=True, exist_ok=True)
    if not spend_csv.is_file() or spend_csv.stat().st_size == 0:
        with spend_csv.open("w", encoding="utf-8", newline="") as f:
            csv.writer(f, lineterminator="\n").writerow(SPEND_HEADER)


def _month_spend_usd(spend_csv: Path, month_prefix: str) -> Decimal:
    total = Decimal("0")
    with spend_csv.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            ts = (row.get("timestamp") or "").strip()
            if ts.startswith(month_prefix):
                raw_cost = (row.get("cost_usd") or "0").strip()
                if raw_cost:
                    total += Decimal(raw_cost)
    return total


RESERVE_USD = Decimal("0.01")  # more than any one request allowed here can cost
_flight_lock = threading.Lock()
_in_flight = 0


@contextmanager
def _locked(spend_csv: Path):
    with spend_csv.open("r+", encoding="utf-8", newline="") as ledger:
        fcntl.flock(ledger, fcntl.LOCK_EX)
        yield ledger
        ledger.flush()


def call_openrouter(
    messages: list[dict[str, str]],
    task: str,
    session: str = "manual",
    model: str = DEFAULT_MODEL,
    max_tokens: int = 512,
    json_object: bool = True,
    live: bool = False,
    reasoning: Optional[bool] = None,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    spend_csv: Path = DEFAULT_SPEND_CSV,
    env_file: Path = DEFAULT_ENV_FILE,
    monthly_cap_usd: Decimal = DEFAULT_MONTHLY_CAP_USD,
    http_post: Optional[Any] = None,
) -> dict[str, Any]:
    """Execute a cached, budget-checked OpenRouter request (offline unless live=True)."""
    body = build_request_body(
        messages=messages,
        model=model,
        max_tokens=max_tokens,
        json_object=json_object,
        reasoning=reasoning,
    )
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    if len(canonical.encode("utf-8")) > MAX_INPUT_BYTES:
        raise LLMBudgetOrPolicyError(
            f"Request payload exceeds {MAX_INPUT_BYTES} byte limit"
        )

    digest = request_digest(body)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{digest}.json"
    _ensure_spend_csv(spend_csv)

    # The ledger is locked to check the cap and again to record the cost, not during the request, so calls can run side
    # by side. Each call in flight counts as RESERVE_USD against the cap until its real cost is written down.
    global _in_flight
    with _flight_lock, _locked(spend_csv):
        if cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            resp = dict(cached["response"])
            resp["cache_hit"] = True
            resp["digest"] = digest
            return resp

        if not live:
            raise LLMBudgetOrPolicyError(
                f"Offline cache miss for {digest[:12]} (pass live=True / --live to call OpenRouter)"
            )

        now = datetime.now(timezone.utc)
        now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        spent = _month_spend_usd(spend_csv, now.strftime("%Y-%m"))
        if spent + RESERVE_USD * _in_flight >= monthly_cap_usd:
            raise LLMBudgetOrPolicyError(
                f"Monthly OpenRouter cap reached: ${spent} >= ${monthly_cap_usd}"
            )
        secret = load_openrouter_key(env_file=env_file)
        _in_flight += 1

    def record(row: list[Any]) -> None:
        with _locked(spend_csv) as ledger:
            ledger.seek(0, 2)
            csv.writer(ledger, lineterminator="\n").writerow([now_iso, session, *row])

    try:
        r = (http_post or requests.post)(
            OPENROUTER_URL,
            headers={"Authorization": f"Bearer {secret}"},
            json=body,
            timeout=60,
            allow_redirects=False,
        )
        if r.status_code != 200:
            record([model, task, 0, 0, "0", "false", f"http_{r.status_code}_{digest[:10]}"])
            raise LLMBudgetOrPolicyError(
                f"OpenRouter rejected request with HTTP {r.status_code} (digest={digest[:12]})"
            )

        data = r.json()
        usage = data.get("usage") or {}
        cost = Decimal(str(usage.get("cost") if usage.get("cost") is not None else "0"))
        record([data.get("model", model), task, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0), f"{cost:.8f}", "false", f"digest={digest[:12]}"])
        msg = data["choices"][0]["message"]
        result = {
            "content": msg.get("content", ""),
            "usage": usage,
            "finish_reason": data["choices"][0].get("finish_reason"),
            "model": data.get("model", model),
            "id": data.get("id", ""),
            "cache_hit": False,
            "digest": digest,
        }
        tmp = cache_file.with_suffix(f".tmp{threading.get_ident()}")
        tmp.write_text(
            json.dumps({"digest": digest, "request": body, "response": result}, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(cache_file)
        return result
    finally:
        with _flight_lock:
            _in_flight -= 1


def main() -> int:
    parser = argparse.ArgumentParser(description="RIS-India OpenRouter DeepSeek client.")
    parser.add_argument("--smoke-test", action="store_true", help="Run minimal JSON connectivity check")
    parser.add_argument("--live", action="store_true", help="Allow live API call on cache miss")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    if not args.smoke_test:
        parser.print_help()
        return 0

    res = call_openrouter(
        messages=[
            {
                "role": "user",
                "content": 'Return only valid JSON: {"ok": true, "service": "openrouter"}',
            }
        ],
        task="smoke_test_deepseek",
        session="session-1-openrouter",
        model=args.model,
        max_tokens=32,
        json_object=True,
        live=args.live,
    )
    usage = res.get("usage") or {}
    print(
        json.dumps(
            {
                "model": res.get("model"),
                "cache_hit": res.get("cache_hit"),
                "digest": res.get("digest", "")[:12],
                "content": res.get("content"),
                "cost_usd": usage.get("cost", 0),
                "total_tokens": usage.get("total_tokens", 0),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
