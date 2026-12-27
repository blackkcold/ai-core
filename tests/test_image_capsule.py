import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import FrozenInstanceError
import json
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from aicore import Core, capsule, images
from aicore.errors import BudgetExceeded, InvalidRequest, UpstreamError
from aicore.store import Store
from aicore.transport import Transport
from ci.image_smoke import fixture


PNG = fixture()
ENCODED = base64.b64encode(PNG).decode()
RESULT = {"data": [{"b64_json": ENCODED}]}
TEXT = "synthetic image subject"


def reply():
    call = {"id": "untrusted-id", "type": "function", "function": {
        "name": "image_generate", "arguments": json.dumps({"prompt": TEXT})}}
    return {"object": "chat.completion", "choices": [{"finish_reason": "tool_calls",
            "message": {"role": "assistant", "content": "private history", "tool_calls": [call]}}]}


class ImageBridge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "image.db")
        self.db = Store(self.path)
        self.addCleanup(self.db.close)
        keys = patch.dict(os.environ, OPENAI_API_KEY="image-credential", OPENROUTER_API_KEY="text-credential")
        keys.start()
        self.addCleanup(keys.stop)
        transport = patch.object(Transport, "request_json", return_value=RESULT)
        self.post = transport.start()
        self.addCleanup(transport.stop)
        self.recipe = capsule.image_example()
        self.proposal = capsule.image_proposal(self.recipe, reply())

    def submit(self, **changes):
        opts = dict(store=self.db, project="reader", request_id="intent", daily_limit=1,
                    confirm_paid=lambda *_: True, free_only=False)
        return capsule.image(self.recipe, self.proposal, **{**opts, **changes})

    def test_inert_then_exact_approval(self):
        text = Mock()
        text.request_json.return_value = reply()
        chat = Core(store=self.db, transport=text)
        result = chat.chat({"provider": "openrouter", "model": "openrouter/free",
                            "messages": [{"role": "user", "content": "private history"}],
                            "tools": [images.image_tool()]})
        self.proposal = capsule.image_proposal(self.recipe, result)
        text.request_json.assert_called_once()
        self.post.assert_not_called()
        self.assertEqual(self.db.quota_snapshot(images.BUCKET)["used_today"], 0)
        with self.assertRaises(FrozenInstanceError):
            self.proposal.prompt = "changed"

        def review(request, policy):
            self.assertEqual(request.prompt, TEXT)
            self.assertEqual(policy["candidate"]["cost"], "metered")
            self.assertEqual((policy["request_id"], policy["daily_limit"]), ("intent", 1))
            result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = "changed"
            return True
        value = self.submit(confirm_paid=review)
        self.assertEqual(value["output"].png, PNG)
        self.assertEqual(self.post.call_args.args, ("POST", "https://api.openai.com/v1/images/generations"))
        self.assertEqual(self.post.call_args.kwargs["body"], dict(
            model=images.MODEL, size="1024x1024", n=1, quality="low", output_format="png", prompt=TEXT))
        self.assertEqual(value["receipt"]["status"], "completed")
        self.assertIsNone(value["receipt"]["price"])
        self.assertEqual(self.db.quota_snapshot("llm:free")["used_today"], 1)
        self.assertEqual(self.db.quota_snapshot(images.BUCKET)["used_today"], 1)
        dump = repr(value) + repr(list(self.db.db.iterdump())) + repr(self.proposal)
        for secret in (TEXT, "private history", ENCODED, "untrusted-id", "image-credential", "text-credential"):
            self.assertNotIn(secret, dump)
        self.assertEqual(self.submit()["receipt"]["status"], "duplicate")
        self.assertEqual(self.submit(project="other")["receipt"]["status"], "budget_exceeded")
        self.post.assert_called_once()

    def test_cross_capability_and_schema(self):
        for patch_data in ({"provider": "auto"}, {"model": "vision"}, {"endpoint": "http://elsewhere"},
                           {"approved": True}, {"budget": "local-chat-v1"}, {"capability": "chat.private"}):
            with self.assertRaises(InvalidRequest):
                capsule.plan({**self.recipe, **patch_data})
        with self.assertRaises(InvalidRequest):
            capsule.invoke(self.recipe, "private", budget=None, request_id="a")
        with self.assertRaises(InvalidRequest):
            capsule.search(self.recipe, "private", store=self.db, project="A", request_id="a")
        with self.assertRaises(InvalidRequest):
            capsule.image_proposal(capsule.search_example(), reply())
        with self.assertRaises(InvalidRequest):
            capsule.image(self.recipe, reply(), store=self.db, project="A", request_id="a")
        self.post.assert_not_called()

    def test_fragments_and_untrusted_arguments(self):
        choice = reply()["choices"][0]
        msg = choice["message"]
        call = msg["tool_calls"][0]
        bad = [None, {}, dict(reply(), object="chat.completion.chunk"), dict(reply(), choices=[choice]*2)]
        for data in ({"delta": {}}, {"finish_reason": "length"}, {"finish_reason": None},
                     {"message": dict(msg, role="user")}, {"message": dict(msg, refusal="no")},
                     {"message": dict(msg, tool_calls=[call, call])}, {"message": dict(msg, tool_calls=[])}):
            bad.append(dict(reply(), choices=[{**choice, **data}]))
        for arguments in (json.dumps({"prompt": "a\x1b[2J"}), json.dumps({"prompt": "x\u202e"}), "", "{", '{"prompt":"x","prompt":"a"}',
                          *[json.dumps({"prompt": "x", key: "secret"}) for key in
                            ("url", "input_file", "approved", "api_key", "request_id", "daily_limit")]):
            value = reply()
            value["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = arguments
            bad.append(value)
        for value in bad:
            with self.assertRaises(InvalidRequest):
                capsule.image_proposal(self.recipe, value)
        self.post.assert_not_called()
        self.assertFalse(self.db.usage())

    def test_disabled_by_default(self):
        r = capsule.image(self.recipe, self.proposal, store=self.db, project="p", request_id="a")
        self.assertEqual(r["receipt"]["status"], "budget_disabled")
        for options in ({"confirm_paid": True}, {"confirm_paid": lambda *_: 1},
                        {"free_only": True}, {"free_only": 0}, {"daily_limit": True}):
            self.assertEqual(self.submit(**options)["receipt"]["requests"], 0)
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            self.assertEqual(self.submit()["receipt"]["status"], "missing_credential")
        self.post.assert_not_called()
        self.assertFalse(self.db.usage())

    def test_failed_review_cannot_disclose_or_dispatch(self):
        result = self.submit(confirm_paid=Mock(side_effect=ValueError(TEXT)))
        self.assertNotIn(TEXT, repr(result))
        self.assertEqual(result["receipt"]["status"], "review_failed")
        self.post.assert_not_called()
        self.assertFalse(self.db.usage())

    def test_racing_and_legacy_limit(self):
        def run(_):
            with closing(Store(self.path)) as db:
                return self.submit(store=db)["receipt"]["status"]
        with ThreadPoolExecutor(4) as pool:
            self.assertCountEqual(pool.map(run, range(6)), ["completed"] + ["duplicate"] * 5)
        with self.assertRaises(BudgetExceeded):
            Core(store=self.db, image_daily_limit=1).generate_image(self.proposal, approved=True, free_only=False)
        self.post.assert_called_once()

    def test_cancel_and_deadline(self):
        cancel = Event()
        cancel.set()
        r = self.submit(cancel=cancel)["receipt"]
        self.assertEqual((r["status"], r["delivery"], r["attempts"]), ("cancelled", "not_sent", 0))
        cancel.clear()
        self.post.side_effect = lambda *a, **kw: cancel.set() or RESULT
        result = self.submit(cancel=cancel)
        self.assertIsNone(result["output"])
        r = result["receipt"]
        self.assertEqual((r["status"], r["delivery"], r["reserved_units"]), ("cancelled", "validated_png", 1))
        self.assertEqual(self.submit()["receipt"]["status"], "duplicate")
        self.post.assert_called_once()

    def test_deadline_while_reserving(self):
        clock = [0]
        reserve = self.db.reserve

        def delay(*args, **kwargs):
            clock[0] += 10
            return reserve(*args, **kwargs)
        with patch.object(self.db, "reserve", side_effect=delay), patch(
                "aicore.images.time.monotonic", side_effect=lambda: clock[0]):
            r = self.submit(timeout=1)["receipt"]
        self.assertEqual((r["status"], r["requests"], r["reserved_units"]), ("deadline", 0, 1))
        self.post.assert_not_called()

    def test_interrupt_during_commit_and_retry(self):
        reserve = self.db.reserve

        def interrupt(*args, **kwargs):
            reserve(*args, **kwargs)
            raise KeyboardInterrupt()
        with patch.object(self.db, "reserve", side_effect=interrupt):
            r = self.submit()["receipt"]
            self.assertEqual((r["status"], r["budget_state"], r["requests"]), ("cancelled", "unknown", 0))
            self.assertIsNone(r["attempts"])
        self.assertEqual(self.submit()["receipt"]["status"], "duplicate")
        self.post.assert_not_called()

    def test_uncertain_never_retry(self):
        for i, (failure, status) in enumerate([(TimeoutError(TEXT), "deadline"),
                (KeyboardInterrupt(), "cancelled"), (UpstreamError(429), "unresolved"),
                ({"data": [{"url": "https://untrusted.invalid/image"}]}, "unresolved")]):
            self.post.side_effect = [failure]
            kw = dict(request_id=f"event{i}", daily_limit=10)
            value = self.submit(**kw)
            r = value["receipt"]
            self.assertEqual((r["status"], r["delivery"], r["requests"]), (status, "unknown", 1))
            self.assertIsNone(value["output"])
            self.assertEqual(self.submit(**kw)["receipt"]["status"], "duplicate")
            self.assertEqual(self.post.call_count, i+1)
