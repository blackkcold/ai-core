import concurrent.futures
from datetime import date
from decimal import localcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aicore.billing import ShadowLedger, read_usage
from aicore.errors import InvalidRequest, UpstreamError
from aicore.price_discovery import TTL, candidates, refresh, parse_page, LIMIT
from aicore.pricing import Route, estimate, freeze, money, pricebook, validate
from aicore.store import Store

DAY = date(2026, 12, 27)
NOW = 1798329600  # UTC 2026-12-27
ROUTE = Route("openai", "gpt-6.2-sol", "standard")
TOKENS = dict(input=1000, cache_read=100, cache_write=0, output=100)
PAGE = (Path(__file__).resolve().parents[1] / "contracts/pricing/v1/openrouter.json").read_bytes()


class PricingTests(unittest.TestCase):
    def test_reviewed_catalog(self):
        book = pricebook()
        self.assertTrue(book["rows"])
        for field, bad in [("revision", True), ("schema_version", 2),
                           ("rows", book["rows"] * 2), ("endpoint", "https://example.org")]:
            with self.assertRaises(InvalidRequest):
                validate({**book, field: bad})
        for bad in (-1, "-1", 1.0, False, "1e5", "0.0000000000000000001",
                    "NaN", "infinity", "1"*200, "1.", " 0"):
            with self.assertRaises(InvalidRequest):
                money(bad)

    def test_tiers_and_unknowns(self):
        snap = freeze(ROUTE, DAY)
        with localcontext() as ctx:
            ctx.prec = 2
            self.assertEqual(estimate(snap, TOKENS)["amount"], "0.00281")
        for tokens, cost in [(272000, "0.544"), (272001, "1.088004")]:
            usage = dict(TOKENS, input=tokens, output=0, cache_read=0)
            self.assertEqual(estimate(snap, usage)["amount"], cost)
        for tier, cost in [("peak", "1.20"), ("off-peak", "0.60")]:
            ds = freeze(Route("deepseek", "deepseek-flash", tier), DAY)
            self.assertEqual(estimate(ds, dict(TOKENS, input=0, cache_read=0,
                                               output=1_000_000))["amount"], cost)
        for bad in (dict(TOKENS, input=True), dict(TOKENS, output=0.0), dict(TOKENS, input=10**13),
                    dict(TOKENS, prompt="private"), dict(TOKENS, cache_write=901),
                    dict(TOKENS, reasoning=101), dict(TOKENS, input=-1)):
            with self.assertRaises(InvalidRequest):
                estimate(snap, bad)
        for usage in ({}, dict(input=1, output=1), dict(TOKENS, reasoning=1),
                      dict(TOKENS, tools=1), dict(TOKENS, cache_write=1)):
            self.assertIsNone(estimate(snap, usage)["amount"])
        for other in (freeze(ROUTE, date(2027, 1, 26)), freeze(ROUTE, date(2026, 12, 26)),
                      freeze(Route("openai", "unknown", "standard"), DAY),
                      freeze(Route("openai", "gpt-6.2-sol", "priority"), DAY)):
            self.assertEqual(estimate(other, TOKENS)["status"], "unknown")

    def test_disjoint_dimensions_and_synthetic_image(self):
        snap = freeze(ROUTE, DAY)
        snap["rows"][0]["rates"].update(reasoning="5", cache_write="3", requests="1", tools="0.2")
        usage = dict(TOKENS, reasoning=10, cache_write=100, requests=1, tools=2)
        self.assertEqual(estimate(snap, usage)["amount"], "1.40286")
        snap["route"]["capability"] = "image.generate"
        self.assertIsNone(estimate(snap, {"images": 2})["amount"])
        snap["rows"][0]["rates"]["images"] = "0.03"
        self.assertEqual(estimate(snap, {"images": 2})["amount"], "0.06")


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "ledger.db"
        self.now = NOW
        self.stores = [Store(str(self.file), clock=lambda: self.now) for _ in range(2)]
        for db in self.stores:
            self.addCleanup(db.close)
        self.store, self.other = self.stores
        self.ledger = ShadowLedger(self.store)

    def test_snapshot_idempotence_tenant_and_no_backfill(self):
        self.store.record_llm("a", "openai", ROUTE.model, 10, 10)
        self.assertEqual(read_usage(self.file, "a"), [])
        ledgers = [self.ledger, ShadowLedger(self.other)]
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            first = list(pool.map(lambda i: ledgers[i%2].begin("a", "evt", ROUTE), range(12)))
            self.assertEqual(sum(first), 1)
            self.now += 100 * TTL
            with patch("aicore.pricing.pricebook", side_effect=AssertionError):
                results = list(pool.map(lambda i: ledgers[i%2].finish(
                    "a", "evt", "success", TOKENS, reported_usd="0.006"), range(12)))
        self.assertEqual(results[0]["estimate"]["amount"], "0.00281")
        self.assertEqual(results[0]["provider_reported_usd"], "0.006")
        self.assertFalse(results[0]["authoritative"])
        self.assertTrue(self.ledger.begin("b", "evt", ROUTE))
        self.assertIsNone(self.ledger.finish("b", "evt", "success", TOKENS)["estimate"]["amount"])
        with self.assertRaises(InvalidRequest):
            self.ledger.finish("a", "evt", "cancelled")
        with self.assertRaises(InvalidRequest):
            self.ledger.begin("a", "evt", Route("openai", "alternate", "standard"))
        self.assertEqual(len(read_usage(self.file, "a")), 1)
        self.assertEqual(self.ledger.usage("third"), [])
        self.assertEqual(self.store.usage(), [])
        self.assertEqual(self.store.llm_usage("a")[0]["calls"], 1)

    def test_interrupted_events_and_missing_terminal_usage(self):
        for status in ("cancelled", "failed", "success"):
            self.ledger.begin("a", status, ROUTE)
            self.assertIsNone(self.ledger.finish("a", status, status,
                              TOKENS if status != "success" else None)["estimate"]["amount"])
        self.ledger.begin("b", "stream", ROUTE)
        with self.assertRaises(InvalidRequest):
            self.ledger.finish("b", "stream", "success", TOKENS, reported_usd=0.1)
        self.assertEqual(self.ledger.usage("b")[0]["outcome"]["terminal"], "pending")

    @patch("aicore.price_discovery._get")
    def test_refresh_single_flight_conditional_and_backoff(self, get):
        get.return_value = PAGE, {"ETag": '"v1"', "Last-Modified": "Sun, 27 Dec 2026 00:00:00 GMT"}
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            outcomes = list(pool.map(lambda i: refresh(self.stores[i%2]), range(12)))
        self.assertEqual(sum(x["requests"] for x in outcomes), 1)
        get.assert_called_once_with({})
        saved = candidates(self.store)
        self.assertEqual(saved["count"], 2)
        self.assertIsNone(saved["models"]["fixture/router"]["prompt"])
        self.assertEqual(saved["models"]["fixture/text"]["input_cache_write"], "0.0000000416666666666667")
        self.now += TTL
        get.side_effect = UpstreamError(304)
        self.assertEqual(refresh(self.store)["status"], "not_modified")
        self.assertEqual(get.call_args.args[0]["If-None-Match"], '"v1"')
        self.assertIn("If-Modified-Since", get.call_args.args[0])
        self.now += TTL
        get.side_effect = None
        self.assertEqual(refresh(self.store)["status"], "unchanged")
        self.now += TTL
        get.return_value = PAGE.replace(b"0.000001", b"0.000004"), {}
        self.assertEqual(refresh(self.store)["diff"]["changed"], ["fixture/text"])
        previous = candidates(self.store)["digest"]
        self.now += TTL
        get.side_effect = UpstreamError(429)
        self.assertTrue(refresh(self.store)["stale"])
        self.now += TTL
        self.assertEqual(refresh(self.other)["status"], "rejected")
        self.now += TTL
        self.assertEqual(refresh(self.store)["requests"], 0)
        self.assertEqual(candidates(self.store)["digest"], previous)
        self.assertEqual(freeze(ROUTE, DAY)["revision"], 1)

    @patch("aicore.price_discovery.Transport.open")
    def test_public_wire_and_zero_network_queries(self, opened):
        response = opened.return_value.__enter__.return_value
        response.status, response.headers = 200, {}
        response.read.return_value = PAGE
        self.assertEqual(refresh(self.store)["status"], "updated")
        self.assertEqual(refresh(self.store)["requests"], 0)
        from aicore.pricing import quote
        quote(ROUTE, TOKENS)
        candidates(self.store)
        self.ledger.begin("a", "one", ROUTE)
        self.ledger.finish("a", "one", "success", TOKENS)
        read_usage(self.file, "a")
        opened.assert_called_once_with("GET", "https://openrouter.ai/api/v1/models?output_modalities=text&limit=1000",
                                       headers={}, timeout=20)
        response.read.assert_called_once_with(LIMIT + 1)

    def test_incomplete_or_conflicting_sources(self):
        doc = json.loads(PAGE)
        for bad in (PAGE.replace(b'"total_count": 2', b'"total_count": 3'),
                    PAGE.replace(b'"next": null', b'"next": "untrusted"'),
                    PAGE.replace(b"fixture/router", b"fixture/text"), b" "* (LIMIT+1),
                    PAGE.replace(b'"-1"', b'"-2"'), PAGE.replace(b'"-1"', b'0.1'),
                    json.dumps(dict(doc, has_more=True)).encode()):
            with self.assertRaises(InvalidRequest):
                parse_page(bad)
