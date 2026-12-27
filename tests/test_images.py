import base64
from dataclasses import FrozenInstanceError
import json
import os
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import Mock, patch

from aicore import Core, Settings
from aicore.errors import BudgetExceeded, InvalidRequest, MissingCredential, ProviderUnavailable, UpstreamError
from aicore.images import ImageRequest, ImageCancelled, ImageTimeout, MODEL, LIMIT, image_tool
from aicore.store import Store
from ci.image_smoke import fixture


APPROVE = dict(approved=True, free_only=False)
ROUTE = dict(provider="openai", model=MODEL)
PROMPT = "private fixture"
CALL = {"id": "id1", "type": "function", "function": {
    "name": "image_generate", "arguments": json.dumps({"prompt": PROMPT})}}
PNG = fixture()
ENCODED = base64.b64encode(PNG).decode()
RESULT = {"data": [{"b64_json": ENCODED}]}


@patch.dict(os.environ, {"OPENAI_API_KEY": "fictional", "OPENROUTER_API_KEY": "other"})
class TestImages(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.network = Mock()
        self.post = self.network.request_json
        self.core = Core(store=self.db, transport=self.network, image_daily_limit=1)
        self.req = ImageRequest(**ROUTE, prompt=PROMPT)

    def test_tool_contract_and_inert_chat(self):
        path = Path(__file__).resolve().parents[1] / "contracts/image/v1/tool.json"
        self.assertEqual(json.loads(path.read_text()), image_tool())
        self.post.side_effect = [{"choices": [{"message": {"tool_calls": [CALL]},
                                               "finish_reason": "tool_calls"}]}, RESULT]
        reply = self.core.chat({"provider": "openrouter", "model": "openrouter/free",
                                "messages": [{"role": "user", "content": "propose"}],
                                "tools": [image_tool()]})
        call, = reply["choices"][0]["message"]["tool_calls"]
        req = ImageRequest.from_tool(call, **ROUTE)
        self.assertEqual(req.prompt, PROMPT)
        with self.assertRaises(FrozenInstanceError):
            req.prompt = "changed"
        with self.assertRaises(InvalidRequest):
            self.core.generate_image(req)
        with self.assertRaises(InvalidRequest):
            self.core.generate_image(req, approved=True)
        with self.assertRaises(BudgetExceeded):
            Core(store=self.db, transport=self.network).generate_image(req, **APPROVE)
        self.assertEqual(self.db.quota_snapshot("image:global")["used_today"], 0)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.kwargs["body"]["tools"], [image_tool()])
        result = self.core.generate_image(req, **APPROVE)
        self.assertEqual(result.png, PNG)
        self.assertEqual(result.mime, "image/png")
        self.assertEqual(self.post.call_count, 2)
        self.post.assert_called_with("POST", "https://api.openai.com/v1/images/generations",
                                     headers={"Authorization": "Bearer fictional"},
                                     body={"model": MODEL, "n": 1, "size": "1024x1024",
                                           "quality": "low", "output_format": "png", "prompt": PROMPT},
                                     timeout=120, max_bytes=12_000_000)
        with self.assertRaises(BudgetExceeded):
            self.core.generate_image(req, **APPROVE)
        self.assertEqual(self.db.quota_snapshot("llm:free")["used_today"], 1)
        self.assertEqual(self.db.quota_snapshot("llm:global")["used_today"], 0)
        self.assertEqual(self.db.quota_snapshot("image:global")["used_today"], 1)
        dump = str(list(self.db.db.iterdump())) + repr(req) + repr(result)
        for secret in (PROMPT, ENCODED, "fictional", "other"):
            self.assertNotIn(secret, dump)

    def test_no_tool_or_unsupported_tool(self):
        self.post.return_value = {"choices": [{"message": {"content": "ordinary text"}}]}
        reply = self.core.chat({"provider": "openrouter", "model": "openrouter/free",
                                "messages": [{"role": "user", "content": "text"}]})
        self.assertFalse(reply["choices"][0]["message"].get("tool_calls"))
        for call in (None, {}, [], dict(CALL, approved=True), dict(CALL, type="other"),
                     dict(CALL, function=dict(CALL["function"], name="shell"))):
            with self.assertRaises(InvalidRequest):
                ImageRequest.from_tool(call, **ROUTE)
        for args in ('{"prompt":"a","prompt":"b"}', '{"prompt":null}', '[]', {}, "x"*50001,
                     *[json.dumps({"prompt": "x", k: True}) for k in
                       ("endpoint", "provider", "model", "path", "approved", "quality", "n", "free_only")]):
            with self.assertRaises(InvalidRequest):
                ImageRequest.from_tool(dict(CALL, function=dict(CALL["function"], arguments=args)), **ROUTE)
        self.assertEqual(self.post.call_count, 1)

    def test_fail_closed(self):
        for provider, model in (("auto", MODEL), ("openai", "vision"), ("openrouter", "openrouter/free")):
            with self.assertRaises(InvalidRequest):
                ImageRequest(provider, model, PROMPT)
        for prompt in ("", "  ", 1, "x"*4001, "\ud800"):
            with self.assertRaises(InvalidRequest):
                ImageRequest(**ROUTE, prompt=prompt)
        for options in ({}, {"approved": True}, {"free_only": False},
                        dict(APPROVE, approved=1), dict(APPROVE, timeout=121)):
            with self.assertRaises(InvalidRequest):
                self.core.generate_image(self.req, **options)
        with self.assertRaises(InvalidRequest):
            self.core.generate_image(CALL, **APPROVE)
        with self.assertRaises(BudgetExceeded):
            Core(Settings(llm_daily_limit=100), store=self.db,
                 transport=self.network).generate_image(self.req, **APPROVE)
        with patch.dict(os.environ, OPENAI_API_KEY=""), self.assertRaises(MissingCredential):
            self.core.generate_image(self.req, **APPROVE)
        self.post.assert_not_called()
        self.assertEqual(self.db.usage(), [])

    def test_reject_output(self):
        core = Core(store=self.db, transport=self.network, image_daily_limit=30)
        for bad in (None, {}, {"data": []}, {"data": RESULT["data"]*2},
                    {"data": [{"url": "http://localhost"}]},
                    {"data": [{"url": "https://example.org", "b64_json": ENCODED}]},
                    dict(RESULT, mime_type="image/jpeg"), dict(RESULT, output_format="webp"),
                    {"data": [{"b64_json": "!"}]}, {"data": [{"b64_json": "A"*(LIMIT*2)}]},
                    *[{"data": [{"b64_json": base64.b64encode(b).decode()}]} for b in
                      (b"not PNG", PNG[:-1], PNG + b"x", PNG[:-1]+b"z", fixture(2), fixture(extra=b"x"))]):
            self.post.return_value = bad
            self.post.reset_mock()
            with self.assertRaises(ProviderUnavailable):
                core.generate_image(self.req, **APPROVE)
            self.post.assert_called_once()

    def test_cancel_before_and_after_submit(self):
        cancel = Event()
        cancel.set()
        with self.assertRaises(ImageCancelled):
            self.core.generate_image(self.req, cancel=cancel, **APPROVE)
        self.post.assert_not_called()
        cancel.clear()
        self.post.side_effect = lambda *a, **kw: cancel.set() or RESULT
        with self.assertRaises(ImageCancelled):
            self.core.generate_image(self.req, cancel=cancel, **APPROVE)
        self.assertEqual(self.db.usage()[0]["status"], "cancelled")
        self.assertEqual(self.db.quota_snapshot("image:global")["used_today"], 1)

    def test_timeout_and_errors_count(self):
        core = Core(store=self.db, transport=self.network, image_daily_limit=3)
        for exc, expected in [(TimeoutError(PROMPT), ImageTimeout), (UpstreamError(429), UpstreamError),
                              (ValueError(PROMPT), ProviderUnavailable)]:
            self.post.side_effect = exc
            with self.assertRaises(expected) as e:
                core.generate_image(self.req, timeout=2, **APPROVE)
            self.assertNotIn(PROMPT, str(e.exception))
            self.assertEqual(self.post.call_args.kwargs["timeout"], 2)
        self.assertEqual(self.db.usage()[0]["calls"], 3)
        self.assertEqual(self.post.call_count, 3)
