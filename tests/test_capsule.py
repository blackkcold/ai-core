from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from aicore import capsule
from aicore.budget import ProjectBudget
from aicore.errors import InvalidRequest
from aicore.store import Store
from aicore.transport import Transport

MODEL = "fixture:latest"
TAGS = {"models": [{"name": MODEL}]}
FINAL = {"model": MODEL, "done": True, "message": {"role": "assistant", "content": "answer-secret"},
         "prompt_eval_count": 5, "eval_count": 2}


def wire(data):
    stream = io.BytesIO(json.dumps(data).encode())
    stream.headers = {}
    return stream


class Offline(unittest.TestCase):
    @patch.object(Store, "__init__", side_effect=AssertionError)
    @patch.object(Transport, "open", side_effect=AssertionError)
    def test_declaration_only(self, network, state):
        recipe = capsule.example(MODEL)
        plan = capsule.plan(recipe)
        self.assertEqual(plan["availability"], "unknown")
        self.assertEqual(plan["reserve_units"], 65)
        self.assertEqual(plan["requests"], 0)
        for changes in ({"version": 1}, {"capability": "other"}, {"model": "auto"},
                        {"provider": "openrouter"}, {"model": "other:cloud"}, {"model": "untagged"},
                        {"endpoint": "https://example.org"}, {"key": "private"}, {"script": "x"},
                        {"budget": None}, {"max_output": True}, {"max_output": 8193},
                        {"stream": True}, {"privacy": "cloud"}, {"project": "victim"}):
            with self.assertRaises(InvalidRequest):
                capsule.plan({**recipe, **changes})
        with self.assertRaises(InvalidRequest):
            capsule.invoke(recipe, "x", budget=None, request_id="x")
        network.assert_not_called()
        state.assert_not_called()

    def test_file(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "recipe"
            recipe = capsule.example(MODEL)
            p.write_text(json.dumps(recipe), encoding="utf-8-sig")
            self.assertEqual(capsule.load(p), recipe)
            for data in ('{"model":"x",' + json.dumps(recipe)[1:], ' '*16385, '[]'):
                p.write_text(data, encoding="utf8")
                with self.assertRaises(InvalidRequest):
                    capsule.load(p)
        with self.assertRaises(InvalidRequest):
            capsule.load("https://example.org/config")


@patch.object(Transport, "open")
class Invocation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "db")
        self.addCleanup(self.store.close)
        self.budget = ProjectBudget(self.store, "demo")
        self.budget.configure(MODEL, 12, 5)
        self.recipe = capsule.example(MODEL, 5)

    def call(self, name="job", **options):
        return capsule.invoke(self.recipe, "prompt-secret", budget=self.budget, request_id=name, **options)

    def test_complete_and_concurrent_replay(self, send):
        def respond(method, url, **opts):
            return wire(TAGS if method == "GET" else FINAL)

        send.side_effect = respond
        # Check lock scope separately from races with other threads.
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.call(), range(4)))
        self.assertEqual(send.call_count, 2)
        self.assertEqual(sum(r["receipt"]["status"] == "duplicate" for r in results), 3)
        success, = [r for r in results if r["receipt"]["status"] == "completed"]
        self.assertEqual(success["output"], "answer-secret")
        self.assertEqual(success["receipt"]["settled_units"], 3)
        self.assertEqual(success["receipt"]["route"]["model"], MODEL)
        self.assertIsNone(success["receipt"]["price"])
        self.assertNotIn("-secret", str(success["receipt"]) + str(list(self.store.db.iterdump())))

    def test_binding_and_preflight(self, send):
        for model, limit in (("another:local", 4), (MODEL, 6)):
            self.recipe = capsule.example(model, limit)
            self.assertEqual(self.call()["receipt"]["status"], "rejected")
        send.assert_not_called()
        self.recipe = capsule.example(MODEL, 4)
        send.return_value = wire({"models": []})
        r = self.call()["receipt"]
        self.assertEqual((r["status"], r["budget_state"], r["attempts"]),
                         ("local_preflight_failed", "released", 0))
        self.assertIsNone(r["route"])
        self.assertEqual(send.call_count, 1)

    def test_unknown_usage_and_interrupt(self, send):
        send.side_effect = [wire(TAGS), wire(dict(FINAL, eval_count=None)), wire(TAGS), KeyboardInterrupt()]
        for status in ("unresolved", "cancelled"):
            r = self.call(status)["receipt"]
            self.assertEqual((r["status"], r["attempts"], r["budget_state"]), (status, 1, "held"))
            self.assertIsNone(r["settled_units"])
            self.assertIsNone(r["usage"])
            self.assertEqual(self.call(status)["receipt"]["status"], "duplicate")
        self.assertEqual(self.call("blocked")["receipt"]["status"], "budget_exceeded")
        self.assertEqual(send.call_count, 4)

    def test_cooperative_cancel(self, send):
        cancel = Event()
        cancel.set()
        self.assertEqual(self.call(cancel=cancel)["receipt"]["status"], "cancelled")
        send.assert_not_called()
        cancel.clear()

        def respond(method, url, **opts):
            self.assertFalse(self.store.db.in_transaction)
            self.assertFalse(self.store.lock._is_owned())
            if method == "POST":
                cancel.set()
            return wire(TAGS if method == "GET" else FINAL)

        send.side_effect = respond
        result = self.call(cancel=cancel)
        self.assertIsNone(result["output"])
        self.assertEqual(result["receipt"]["status"], "cancelled")
        self.assertEqual(result["receipt"]["settled_units"], 3)

    def test_total_deadline(self, send):
        clock = [0]

        def slow(method, url, **opts):
            self.assertLessEqual(opts["timeout"], 1)
            clock[0] += 2
            return wire(TAGS)

        send.side_effect = slow
        with patch("aicore.capsule.monotonic", side_effect=lambda: clock[0]):
            r = self.call(timeout=1)["receipt"]
        self.assertEqual((r["status"], r["attempts"], r["budget_state"]), ("deadline", 0, "released"))
        self.assertEqual(send.call_count, 1)

    def test_partial_and_inert_tool(self, send):
        send.side_effect = [wire(TAGS), wire(dict(FINAL, done_reason="length")), wire(TAGS),
                            wire(dict(FINAL, message={"role": "assistant", "tool_calls": [{"id": "x"}]}))]
        self.assertEqual(self.call()["receipt"]["status"], "partial")
        result = self.call("tool")
        self.assertEqual(result["receipt"]["status"], "unsupported_response")
        self.assertIsNone(result["output"])
        self.assertEqual(send.call_count, 4)

    def test_deadline_shrinks_and_late_response_settles(self, send):
        clock = [0]
        timeouts = []

        def slow(method, url, **opts):
            timeouts.append(opts["timeout"])
            clock[0] += 0.75
            return wire(TAGS if method == "GET" else FINAL)

        send.side_effect = slow
        with patch("aicore.capsule.monotonic", side_effect=lambda: clock[0]):
            result = self.call(timeout=1)
        self.assertEqual(timeouts, [1, 0.25])
        self.assertEqual(result["receipt"]["status"], "deadline")
        self.assertEqual(result["receipt"]["settled_units"], 3)
        self.assertIsNone(result["output"])

    def test_overrun_never_replays_through_existing_budget(self, send):
        send.side_effect = [wire(TAGS), wire(dict(FINAL, eval_count=8))]
        receipt = self.call()["receipt"]
        self.assertEqual(receipt["status"], "overrun")
        self.assertEqual(receipt["budget_state"], "held")
        self.assertEqual(receipt["usage"]["output"], 8)
        self.assertIsNone(receipt["settled_units"])
        with self.assertRaises(InvalidRequest):
            self.budget.chat("job", "retry", max_output=5)
        self.assertEqual(send.call_count, 2)
