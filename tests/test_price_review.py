from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from aicore.errors import InvalidRequest, UpstreamError
from aicore.price_candidates import catalog, validate
from aicore.price_discovery import TTL, candidates
from aicore.pricing import pricebook
from aicore.store import Store
from ci.price_review import review

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "contracts/pricing/v1/openrouter.json").read_bytes()
DAY = date(2026, 12, 27)


class PriceReview(TestCase):
    def setUp(self):
        self.now = 1798329600
        self.db = Store(clock=lambda: self.now)
        self.addCleanup(self.db.close)

    @patch("aicore.price_discovery._get")
    def test_passive(self, get):
        doc = catalog(DAY)
        self.assertEqual(doc["requests"], 0)
        self.assertTrue(doc["candidate_only"])
        self.assertEqual({r["provider"] for r in doc["rows"]}, {"gemini", "openai", "deepseek", "openrouter"})
        for row in doc["rows"]:
            checked = date.fromisoformat(row["checked"])
            index = doc["rows"].index(row)
            self.assertFalse(catalog(checked)["rows"][index]["stale"])
            for offset in (-1, 30):
                self.assertTrue(catalog(checked + timedelta(days=offset))["rows"][index]["stale"])
        self.assertNotIn("gemini", {r["provider"] for r in pricebook()["rows"]})
        get.assert_not_called()

    def test_invalid(self):
        for update in ({"input": -1}, {"output": "-1"}, {"input": 1.1}, {"source": "https://example.org"},
                       {"endpoint": "override"}, {"checked": "tomorrow"}, {"effective": "2026-12-27"}):
            raw = json.loads((ROOT / "aicore/price_candidates.json").read_bytes())
            raw["rows"][0].update(update)
            with self.assertRaises(InvalidRequest):
                validate(raw)

    @patch("aicore.price_discovery._get")
    def test_daily(self, get):
        get.return_value = PAGE.replace(b"fixture/text", b"openai/gpt-4o-mini"), {"ETag": "fixture"}
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: review(self.db)["openrouter"], range(8)))
        self.assertEqual(sum(x["requests"] for x in results), 1)
        get.assert_called_once_with({})
        result = next(r for r in results if r["requests"])
        self.assertIsNone(result["changes"])
        self.assertEqual(result["unknown"], 1)
        self.assertIsNone(candidates(self.db))
        self.now += TTL
        get.side_effect = UpstreamError(304)
        same = review(self.db)["openrouter"]
        self.assertEqual(same["requests"], 1)
        self.assertEqual(same["changes"]["added"]["count"], 0)
        self.assertEqual(get.call_args.args[0]["If-None-Match"], "fixture")
        self.now += TTL
        get.side_effect = None
        get.return_value = get.return_value[0].replace(b"fixture/router", b"fixture/new").replace(
            b"0.000001", b"0.00000015").replace(b"0.000002", b"0.0000006"), {}
        changed = review(self.db)["openrouter"]
        self.assertEqual(changed["changes"]["missing"]["first_20"], ["fixture/router"])
        self.assertEqual(changed["changes"]["added"]["first_20"], ["fixture/new"])
        self.assertEqual(changed["changes"]["changed"]["first_20"], ["openai/gpt-4o-mini"])
        sample = next(r for r in changed["samples"] if r["model"] == "openai/gpt-4o-mini")
        self.assertIs(sample["differs_from_repo"], False)
        self.assertEqual(sample["last_good"]["input"], "0.15")
        self.now += TTL
        get.return_value = PAGE.replace(b'"total_count": 2', b'"total_count": 3'), {}
        failed = review(self.db)["openrouter"]
        self.assertEqual(failed["status"], "rejected")
        self.assertEqual(failed["digest"], changed["digest"])
        self.assertTrue(failed["stale"])
        self.assertIsNone(failed["changes"])
        self.assertEqual(review(self.db)["openrouter"]["requests"], 0)

    def test_workflow_scope(self):
        workflow = (ROOT / ".github/workflows/price-review.yml").read_text()
        for expected in ("contents: read", "github.run_attempt == 1", "cancel-in-progress: false",
                         "actions/cache/restore@", "actions/cache/save@", "actions/upload-artifact@"):
            self.assertIn(expected, workflow)
        for denied in ("pull_request", "push:", "write", "secrets.", "workflow_dispatch"):
            self.assertNotIn(denied, workflow)
