"""Real adapter and transport decoder, synthetic wire responses only."""
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from aicore import Core, Settings, profiles
from aicore.billing import ShadowLedger
from aicore.errors import BudgetExceeded, ProviderUnavailable
from aicore.llm import ChatGateway
from aicore.service import Service
from aicore.store import Store
from aicore.transport import Transport


RAW = (Path(__file__).resolve().parents[1] / "contracts/billing/v1/openrouter.json").read_bytes()
REQUEST = dict(provider="openrouter", model="openrouter/free",
               messages=[{"role": "user", "content": "private input"}])
AUTO = {"messages": REQUEST["messages"]}
FINAL = b'{"choices":[{"delta":{},"finish_reason":"stop"}],"usage":' + RAW.split(b'"usage":')[1]
TEXT = b'{"choices":[{"delta":{"content":"private output"}}]}'
STOP = b'{"choices":[{"delta":{},"finish_reason":"stop"}]}'
DONE = b'[DONE]'


def sse(*events):
    return b": keepalive\n\n" + b"".join(b"data: " + b" ".join(e.splitlines()) + b"\n\n" for e in events)


class Wire(Transport):
    def __init__(self, response=RAW):
        self.response = response
        self.sent = []

    def open(self, method, url, **kwargs):
        self.sent.append((method, url, kwargs))
        if method == "GET":
            self.assert_local(url)
            payload = b'{"models":[],"data":[]}'
        else:
            if isinstance(self.response, Exception):
                raise self.response
            payload = self.response
        stream = io.BytesIO(payload)
        stream.headers = {}
        return stream

    def assert_local(self, url):
        if not url.startswith("http://127.0.0.1:"):
            raise AssertionError("unexpected remote lookup")


@patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic-key"})
class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.wire = Wire()
        self.settings = Settings(capture_openrouter_usage=True)
        self.gateway = Service(self.settings, store=self.db, transport=self.wire).chat

    def outcome(self, tenant="local"):
        row, = ShadowLedger(self.db).usage(tenant)
        return row["outcome"]

    def assert_observed(self, outcome):
        self.assertFalse(outcome["authoritative"])
        self.assertIsNone(outcome["provider_reported_usd"])
        self.assertIsNone(outcome["estimate"]["amount"])
        self.assertEqual(outcome["usage"], {"input": 100, "output": 30,
                         "cache_read": 12, "cache_write": 0, "reasoning": 6})
        self.assertEqual(outcome["openrouter"], {"version": 1, "state": "observed",
                         "is_byok": True, "router_credits": "0.000123456789012345678901",
                         "upstream_inference_cost": "0.000024", "upstream_unit": None})

    def test_default_off_and_wire_parity(self):
        with patch.dict(os.environ, AI_CORE_CAPTURE_OPENROUTER_USAGE="true"):
            self.assertFalse(Settings.from_env().capture_openrouter_usage)
        with patch.dict(os.environ, AI_CORE_CAPTURE_OPENROUTER_USAGE="1"):
            self.assertTrue(Settings.from_env().capture_openrouter_usage)
        before = Core(store=self.db, transport=self.wire).chat(dict(REQUEST, capture_openrouter_usage=True))
        self.assertIsNone(self.db.db.execute("SELECT 1 FROM sqlite_master WHERE name='shadow_events'").fetchone())
        after = Core(self.settings, store=self.db, transport=self.wire).chat(REQUEST)
        self.assertEqual(before, after)
        self.assertEqual(len(self.wire.sent), 2)
        self.assertEqual(self.wire.sent[0], self.wire.sent[1])
        self.assertEqual(after["usage"], dict(prompt_tokens=100, completion_tokens=30,
                                              total_tokens=130, known=True))
        self.assert_observed(self.outcome())
        self.assertEqual(self.db.llm_usage()[0]["calls"], 2)
        self.assertEqual(self.db.quota_snapshot("llm:free")["used_today"], 2)
        dump = str(list(self.db.db.iterdump()))
        for secret in ("private input", "private output", "synthetic-provider-id",
                       "private metadata", "synthetic-key"):
            self.assertNotIn(secret, dump)

    def test_auto_and_profile(self):
        self.gateway.chat(AUTO, tenant="a")
        self.assertEqual([x[0] for x in self.wire.sent], ["GET", "GET", "POST"])
        self.assert_observed(self.outcome("a"))
        profile = dict(version=1, id="test", provider="openrouter", model="openrouter/free",
                       region="global", enabled=True, daily_limit=1, free_only=True)
        profiles.chat(profile, "fixture", self.settings, self.db, transport=self.wire)
        self.assert_observed(self.outcome())
        self.assertEqual(len(self.wire.sent), 4)

    def test_stream_terminal_and_parity(self):
        self.wire.response = sse(TEXT, STOP, FINAL, DONE)
        before = list(ChatGateway(self.db, self.wire).stream(REQUEST))
        after = list(self.gateway.stream(REQUEST))
        self.assertEqual([{**c, "id": ""} for c in before], [{**c, "id": ""} for c in after])
        self.assertEqual(len(self.wire.sent), 2)
        self.assertEqual(self.wire.sent[0], self.wire.sent[1])
        self.assert_observed(self.outcome())
        self.assertEqual(self.db.llm_usage()[0]["input_tokens"], 200)

    def test_stream_ambiguous_incomplete_and_auto(self):
        cases = [(sse(TEXT, DONE), "missing"), (sse(TEXT, FINAL), "incomplete"),
                 (sse(TEXT, FINAL, FINAL, DONE), "ambiguous"),
                 (sse(TEXT, FINAL, TEXT, DONE), "ambiguous"),
                 (sse(TEXT, b'{"error":{"message":"private"}}', FINAL, DONE), "ambiguous"),
                 (sse(TEXT, STOP, FINAL.replace(b'"stop"', b'"length"'), DONE), "invalid"),
                 (sse(TEXT, FINAL.replace(b'"stop"', b'null'), DONE), "invalid")]
        for i, (response, expected) in enumerate(cases):
            self.wire.response = response
            list(self.gateway.stream(REQUEST, tenant=str(i)))
            result = self.outcome(str(i))
            self.assertEqual(result["openrouter"]["state"], expected)
            self.assertIsNone(result["usage"])
            self.assertIsNone(result["estimate"]["amount"])
        self.wire.response = sse(TEXT, STOP, FINAL, DONE)
        list(self.gateway.stream(AUTO))
        self.assert_observed(self.outcome())
        self.assertEqual(len(self.wire.sent), len(cases)+3)

    def test_non_router_and_paid_chat_stay_separate(self):
        gateway = ChatGateway(self.db, self.wire, daily_limit=2, capture_openrouter_usage=True)
        with patch.dict(os.environ, OPENAI_API_KEY="other"):
            gateway.chat(dict(REQUEST, provider="openai", model="fixture"))
        self.assertEqual(ShadowLedger(self.db).usage("local"), [])
        gateway.chat(dict(REQUEST, model="fixture/paid"))
        self.assert_observed(self.outcome())
        self.assertEqual(self.db.quota_snapshot("llm:global")["used_today"], 2)
        self.assertEqual(self.db.quota_snapshot("llm:free")["used_today"], 0)
        self.assertEqual(len(self.wire.sent), 2)

    def test_cancel_failure_and_gate(self):
        self.wire.response = sse(TEXT, FINAL, DONE)
        stream = self.gateway.stream(REQUEST)
        next(stream)
        next(stream)
        stream.close()
        self.assertEqual(self.outcome()["openrouter"]["state"], "cancelled")
        self.wire.response = ProviderUnavailable("unavailable")
        with self.assertRaises(ProviderUnavailable):
            self.gateway.chat(REQUEST, tenant="err")
        self.assertEqual(self.outcome("err")["terminal"], "failed")
        with self.assertRaises(BudgetExceeded):
            self.gateway.chat(dict(REQUEST, model="paid"), tenant="blocked")
        self.assertFalse(ShadowLedger(self.db).usage("blocked"))
        self.assertEqual(len(self.wire.sent), 2)
        self.assertEqual(self.db.quota_snapshot("llm:free")["used_today"], 2)

    def test_missing_zero_and_invalid(self):
        self.wire.response = b'{"choices":[{"message":{}}],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7,"cost":0,"is_byok":false}}'
        self.gateway.chat(REQUEST)
        outcome = self.outcome()
        self.assertEqual(outcome["usage"], {"input": 5, "output": 2})
        self.assertEqual(outcome["openrouter"]["router_credits"], "0")
        self.assertIsNone(outcome["openrouter"]["upstream_inference_cost"])
        self.assertFalse(outcome["openrouter"]["is_byok"])
        for i, bad in enumerate([b'-1', b'true', b'1e300', b'1e-300', b'"0.2"', b'NaN',
                                 b'0, "cost":1']):
            self.wire.response = RAW.replace(b"0.000123456789012345678901", bad)
            self.gateway.chat(REQUEST, tenant=str(i))
            self.assertEqual(self.outcome(str(i))["openrouter"]["state"], "invalid")
        for i, bad in enumerate([RAW.replace(b'130', b'120'), RAW.replace(b': 12,', b': 110,'),
                                 RAW.replace(b': 6}', b': 31}'), RAW.replace(b'100,', b'true,')]):
            self.wire.response = bad
            tenant = "bad" + str(i)
            self.gateway.chat(REQUEST, tenant=tenant)
            self.assertIsNone(self.outcome(tenant)["usage"])

    def test_concurrent_dispatch_and_storage_failure(self):
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i: self.gateway.chat(REQUEST, tenant=str(i%2)), range(10)))
        ledger = ShadowLedger(self.db)
        rows = ledger.usage("0") + ledger.usage("1")
        self.assertEqual(len(set(r["event"] for r in rows)), 10)
        self.assertEqual(len(ledger.usage("0")), 5)
        for row in rows:
            self.assert_observed(row["outcome"])
        with patch.object(ShadowLedger, "_commit", side_effect=RuntimeError("private error")), \
                self.assertLogs("aicore.router_usage") as logs:
            self.gateway.chat(REQUEST)
        self.assertNotIn("private error", str(logs.output))
        self.assertEqual(self.outcome()["terminal"], "pending")
        self.assertEqual(len(self.wire.sent), 11)
