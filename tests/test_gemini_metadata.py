"""Synthetic native GenerateContent traffic. No provider access or price updates."""
import io
import json
import os
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from aicore.llm import ChatGateway, _normalized
from aicore.pricing import estimate, quote, Route
from aicore.store import Store

REQUEST = {"provider": "gemini", "model": "gemini-2.5-pro",
           "messages": [{"role": "user", "content": "fixture"}]}
VERSION = "gemini-3.8-flash"
COUNTS = dict(promptTokenCount=10000, cachedContentTokenCount=0, candidatesTokenCount=1000,
              thoughtsTokenCount=1000, toolUsePromptTokenCount=0, totalTokenCount=12000)


@patch.dict(os.environ, {"GEMINI_API_KEY": "fixture"})
class GeminiMetadata(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.transport = Mock()
        self.gateway = ChatGateway(self.store, self.transport, daily_limit=3,
                                   capture_openrouter_usage=True)

    def test_native_json(self):
        self.transport.request_json.return_value = {
            "modelVersion": VERSION, "usageMetadata": {**COUNTS, "private": "ignored"},
            "candidates": [{"content": {"parts": [{"text": "fixture"}]}}]}
        result = self.gateway.chat(REQUEST)
        self.transport.request_json.assert_called_once()
        self.assertEqual(result["model"], REQUEST["model"])
        self.assertEqual(result["usage"], dict(prompt_tokens=10000, completion_tokens=1000,
                                               total_tokens=11000, known=True))
        self.assertEqual(result["gemini_metadata"], dict(COUNTS, modelVersion=VERSION))
        self.assertNotIn("receipt", result)
        self.assert_ledger()

    def assert_ledger(self):
        self.assertEqual(self.store.llm_usage(), [
            dict(provider="gemini", model=REQUEST["model"], calls=1,
                 input_tokens=10000, output_tokens=1000)])

    def test_stream_snapshots(self):
        start = {"modelVersion": VERSION, "candidates": [{"content": {"parts": [{"text": "a"}]}}]}
        end = {"usageMetadata": COUNTS}
        frames = [start, {"modelVersion": VERSION}, end, end]
        self.transport.open.return_value = io.BytesIO(
            "".join("data: " + json.dumps(o) + "\n\n" for o in frames).encode())
        chunks = list(self.gateway.stream(REQUEST))
        self.transport.open.assert_called_once()
        self.assertTrue(all(c["model"] == REQUEST["model"] for c in chunks))
        self.assertEqual([c["gemini_metadata"] for c in chunks if "gemini_metadata" in c],
                         [{"modelVersion": VERSION}, COUNTS, COUNTS])
        self.assertEqual(chunks[-1]["usage"], dict(prompt_tokens=10000, completion_tokens=1000))
        self.assert_ledger()

    def test_omission_zero_and_protocol_isolation(self):
        raw = {"usageMetadata": {"thoughtsTokenCount": 0, "cachedContentTokenCount": 40,
                                 "promptTokenCount": 100, "toolUsePromptTokenCount": 5,
                                 "totalTokenCount": False, "candidatesTokenCount": -1},
               "modelVersion": "invalid\nvalue"}
        self.transport.request_json.return_value = raw
        result = self.gateway.chat(REQUEST)
        self.assertEqual(result["gemini_metadata"], dict(thoughtsTokenCount=0,
                         cachedContentTokenCount=40, promptTokenCount=100, toolUsePromptTokenCount=5))
        self.assertFalse(result["usage"]["known"])
        self.assertNotIn("gemini_metadata", _normalized("gemini", "m", "gemini", {}))
        self.assertNotIn("gemini_metadata", _normalized("openai", "m", "openai", raw))

    def test_partial_stream_has_no_inferred_total_or_receipt(self):
        frame = {"modelVersion": VERSION, "usageMetadata": {"promptTokenCount": 12}}
        self.transport.open.return_value = io.BytesIO(
            ("data: " + json.dumps(frame) + "\n\ndata: {").encode())
        chunks = list(self.gateway.stream(REQUEST))
        self.assertEqual(chunks[-1]["gemini_metadata"], dict(modelVersion=VERSION, promptTokenCount=12))
        self.assertIsNone(self.store.llm_usage()[0]["output_tokens"])
        self.assertNotIn("receipt", chunks[-1])

    def test_fixture_prices_only(self):
        usage = dict(input=COUNTS["promptTokenCount"], cache_read=0, cache_write=0,
                     output=COUNTS["candidatesTokenCount"] + COUNTS["thoughtsTokenCount"],
                     reasoning=COUNTS["thoughtsTokenCount"])
        for model in (VERSION, REQUEST["model"]):
            result = quote(Route("gemini", model, "standard"), usage)
            self.assertEqual((result["status"], result["amount"]), ("unknown", None))
        for inp, out, expected in (("0.75", "3.75", "0.015"), ("1.5", "7.5", "0.030")):
            row = dict(min_input=0, max_input=None, source="fixture",
                       rates=dict(input=inp, output=out, reasoning=out))
            snap = dict(route={"capability": "chat"}, reason=None, rows=[row])
            self.assertEqual(Decimal(estimate(snap, usage)["amount"]), Decimal(expected))
