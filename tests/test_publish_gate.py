"""The first push waits for 10,000 papers analysed."""
import importlib.util
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "publish.py"


@unittest.skipUnless(SCRIPT.is_file(), "the publishing script is not part of the public copy")
class TestPublishGate(unittest.TestCase):
    def test_gate(self):
        spec = importlib.util.spec_from_file_location("publish", SCRIPT)
        publish = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publish)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "docs").mkdir()
            for n, ok in ((9_999, False), (10_000, True)):
                (Path(d) / "docs" / "summary.json").write_text(json.dumps({"screened": n}))
                self.assertEqual(publish.ready(Path(d)), (ok, n))

    def test_pace_never_plans_more_than_the_month_allows(self):
        spec = importlib.util.spec_from_file_location("pace", SCRIPT.with_name("pace.py"))
        pace = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pace)
        self.assertEqual(pace.pace(9.6, datetime(2026, 12, 20)), 0)
        self.assertAlmostEqual(pace.pace(0, datetime(2026, 12, 1)) * 124, pace.MONTH_USD, delta=0.1)


if __name__ == "__main__":
    unittest.main()
