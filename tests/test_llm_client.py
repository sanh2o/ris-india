"""Unit tests for the cached, budget-capped OpenRouter DeepSeek client."""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC_DIR))

from pipeline.llm_client import (  # noqa: E402
    DEFAULT_MODEL,
    LLMBudgetOrPolicyError,
    call_openrouter,
    load_openrouter_key,
)


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class TestLLMClient(unittest.TestCase):
    def test_load_key_from_env_and_file(self):
        with tempfile.TemporaryDirectory() as td:
            env_f = Path(td) / "openrouter.env"
            env_f.write_text("OPENROUTER_API_KEY=sk-or-test-file-key\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_openrouter_key(env_f), "sk-or-test-file-key")
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-env-key"}, clear=True):
                self.assertEqual(load_openrouter_key(env_f), "sk-or-env-key")

    def test_offline_cache_miss_blocks_and_mocked_live_caches(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache_dir = root / "cache"
            spend_csv = root / "spend.csv"
            env_f = root / "openrouter.env"
            env_f.write_text("OPENROUTER_API_KEY=sk-or-mock-key\n", encoding="utf-8")
            msgs = [{"role": "user", "content": "ping"}]

            with self.assertRaises(LLMBudgetOrPolicyError):
                call_openrouter(msgs, task="t1", live=False, cache_dir=cache_dir, spend_csv=spend_csv, env_file=env_f)

            calls = []

            def fake_post(url, headers, json, timeout, allow_redirects):
                calls.append((url, json["model"], json["provider"]))
                return _FakeResp(
                    200,
                    {
                        "id": "gen-1",
                        "model": DEFAULT_MODEL,
                        "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.00001},
                    },
                )

            with patch.dict(os.environ, {}, clear=True):
                res1 = call_openrouter(
                    msgs,
                    task="t1",
                    live=True,
                    cache_dir=cache_dir,
                    spend_csv=spend_csv,
                    env_file=env_f,
                    http_post=fake_post,
                )
            self.assertFalse(res1["cache_hit"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][1], DEFAULT_MODEL)
            self.assertEqual(calls[0][2], {"data_collection": "deny"})

            # Second call offline must hit SHA-256 cache without calling fake_post
            res2 = call_openrouter(
                msgs,
                task="t1",
                live=False,
                cache_dir=cache_dir,
                spend_csv=spend_csv,
                env_file=env_f,
                http_post=fake_post,
            )
            self.assertTrue(res2["cache_hit"])
            self.assertEqual(len(calls), 1)

            with spend_csv.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["task"], "t1")

    def test_monthly_budget_cap_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache_dir = root / "cache"
            spend_csv = root / "spend.csv"
            env_f = root / "openrouter.env"
            env_f.write_text("OPENROUTER_API_KEY=sk-or-mock-key\n", encoding="utf-8")
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            spend_csv.write_text(
                f"timestamp,session,model,task,input_tokens,output_tokens,cost_usd,cache_hit,notes\n"
                f"{now_iso},s1,{DEFAULT_MODEL},prev,100,50,10.00000000,false,test\n",
                encoding="utf-8",
            )
            with self.assertRaises(LLMBudgetOrPolicyError):
                call_openrouter(
                    [{"role": "user", "content": "over budget"}],
                    task="t2",
                    live=True,
                    cache_dir=cache_dir,
                    spend_csv=spend_csv,
                    env_file=env_f,
                    monthly_cap_usd=Decimal("10.00"),
                )

    def test_calls_side_by_side_cannot_pass_the_cap(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "openrouter.env").write_text("OPENROUTER_API_KEY=sk-or-mock-key\n", encoding="utf-8")
            together = threading.Barrier(3, timeout=10)  # only passes if three requests really are in flight at once

            def post(*_a, **_k):
                together.wait()
                return _FakeResp(200, {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}], "usage": {"cost": 0.01}})

            def call(i):
                try:
                    call_openrouter([{"role": "user", "content": str(i)}], task="t", live=True, cache_dir=root / "c", spend_csv=root / "s.csv",
                                    env_file=root / "openrouter.env", monthly_cap_usd=Decimal("0.03"), http_post=post)
                    return True
                except LLMBudgetOrPolicyError:
                    return False

            with ThreadPoolExecutor(8) as ex:
                self.assertEqual(sum(ex.map(call, range(8))), 3)


if __name__ == "__main__":
    unittest.main()
