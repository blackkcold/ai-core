"""Copy the host example outside the checkout and run with -I against an installed wheel."""
from contextlib import closing
import io
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from aicore import capsule
from aicore.budget import ProjectBudget
from aicore.errors import InvalidRequest
from aicore.store import Store

# Static example from this checkout only. The host never imports a recipe path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import private_sdk as host
sys.path.pop(0)

SDK = False
MODEL = "fixture:latest"
TEXT = "fixture-private"
TAGS = {"models": [{"name": MODEL}]}
FINAL = {"model": MODEL, "done": True, "message": {"role": "assistant", "content": "reply-private"},
         "prompt_eval_count": 5, "eval_count": 2}


def wire(data):
    stream = io.BytesIO(json.dumps(data).encode())
    stream.headers = {}
    return stream


def request(adapter):
    fields = ({"max_completion_tokens": 4} if adapter is host.completions else
              {"options": {"num_predict": 4}, "stream": False, "tools": []})
    return {"model": MODEL, "messages": [{"role": "user", "content": TEXT}], **fields}


class HostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name, "app.json")
        path.write_text(json.dumps(capsule.example(MODEL, 4)), encoding="utf8")
        self.recipe = capsule.load_bundle(path)["chat.private"]
        self.db = self.enterContext(closing(Store(path.with_suffix(".db"))))
        self.budget = ProjectBudget(self.db, "reader")
        self.budget.configure(MODEL, ceiling=10, max_output=4)
        self.send = self.enterContext(patch("urllib.request.OpenerDirector.open"))

    def call(self, adapter, intent, **kw):
        args = dict(budget=self.budget, intent=intent, **kw)
        if SDK:
            result, receipt = host.sdk_chat(adapter, self.recipe, TEXT, **args)
            if result is not None:
                self.assertEqual(type(result).__name__,
                                 "ChatCompletion" if adapter is host.completions else "ChatResponse")
                result = result.model_dump(exclude_none=True)
            return result, receipt
        return adapter(self.recipe, dict(request(adapter), model=self.recipe["model"]), **args)

    def test_input(self):
        self.assertEqual(host.doctor(self.recipe)["requests"], 0)
        with self.assertRaises(InvalidRequest):
            host.doctor(capsule.search_example())
        for adapter in (host.completions, host.native):
            body = request(adapter)
            for extra in ({"stream": True}, {"model": "other:cloud"}, {"tools": [{}]},
                          {"project": "other"}, {"api_key": "x"}, {"url": "https://example.invalid"},
                          {"messages": body["messages"] * 2}, {"messages": [{"role": "user", "content": []}]},
                          {"max_completion_tokens": True}, {"options": {"num_predict": 5}}):
                with self.assertRaises(InvalidRequest):
                    adapter(self.recipe, dict(body, **extra), budget=self.budget, intent="invalid")
        self.send.assert_not_called()
        self.assertEqual(self.budget.status()["available"], 10)

    def test_shared_id_and_usage(self):
        self.send.side_effect = [wire(TAGS), wire(FINAL), wire(TAGS), wire(dict(FINAL, done_reason="length"))]
        first, receipt = self.call(host.completions, "one")
        self.assertEqual(first["choices"][0]["message"]["content"], "reply-private")
        self.assertEqual(first["usage"]["total_tokens"], 7)
        self.assertEqual(receipt["settled_units"], 3)
        self.assertIsNone(receipt["price"])
        self.assertEqual(self.call(host.native, "one")[1]["status"], "duplicate")
        second, partial = self.call(host.native, "two")
        self.assertEqual((second["done_reason"], second["eval_count"], partial["status"]),
                         ("length", 2, "partial"))
        self.assertEqual(self.call(host.completions, "three")[1]["status"], "budget_exceeded")
        self.assertEqual(self.budget.status()["available"], 4)
        self.assertNotIn("-private", str(receipt) + str(partial) + str(list(self.db.db.iterdump())))
        requests = [c.args[0] for c in self.send.call_args_list]
        self.assertEqual([r.get_method() for r in requests], ["GET", "POST"] * 2)
        for req in requests:
            self.assertTrue(req.full_url.startswith("http://127.0.0.1:11434/api/"))
            self.assertFalse(req.has_header("Authorization"))

    def test_uncertain(self):
        self.send.side_effect = [wire(TAGS), wire(dict(FINAL, eval_count=None)), wire(TAGS), TimeoutError()]
        for adapter, intent in ((host.native, "missing"), (host.completions, "lost")):
            result, r = self.call(adapter, intent)
            self.assertIsNone(result)
            self.assertEqual((r["status"], r["usage"], r["budget_state"]), ("unresolved", None, "held"))
            self.assertEqual(self.call(adapter, intent)[1]["status"], "duplicate")
        self.assertEqual(self.send.call_count, 4)
        self.assertEqual(self.budget.status()["available"], 0)

    def test_late_cancel(self):
        stop = Event()

        def send(req, **kwargs):
            if req.get_method() == "GET":
                return wire(TAGS)
            stop.set()
            return wire(FINAL)

        self.send.side_effect = send
        value, receipt = self.call(host.completions, "late", cancel=stop)
        self.assertIsNone(value)
        self.assertEqual((receipt["status"], receipt["settled_units"]), ("cancelled", 3))
        self.assertEqual(self.call(host.native, "late")[1]["status"], "duplicate")
        self.assertEqual(self.send.call_count, 2)

    def test_cancel_and_mismatch(self):
        stop = Event()
        stop.set()
        self.assertEqual(self.call(host.native, "cancel", cancel=stop)[1]["status"], "cancelled")
        self.recipe = capsule.example("other:latest", 4)
        self.assertEqual(self.call(host.completions, "wrong")[1]["status"], "rejected")
        self.send.assert_not_called()
        self.assertEqual(self.budget.status()["available"], 10)


if __name__ == "__main__":
    if "--sdk" in sys.argv:
        sys.argv.remove("--sdk")
        SDK = True
    unittest.main()
