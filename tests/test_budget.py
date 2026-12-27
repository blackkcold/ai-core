import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aicore.budget import ProjectBudget
from aicore.errors import BudgetExceeded, InvalidRequest, ProviderUnavailable
from aicore.store import Store
from aicore.transport import Transport

MODEL = "fixture:latest"
OK = {"model": MODEL, "done": True, "message": {"role": "assistant", "content": "private-answer"},
      "prompt_eval_count": 4, "eval_count": 2}
LIST = {"models": [{"name": MODEL}]}


def wire(data):
    response = io.BytesIO(data if isinstance(data, bytes) else json.dumps(data).encode())
    response.headers = {}
    return response


class VirtualBudget(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "budget.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.a = ProjectBudget(self.store, "alpha")
        self.a.configure(MODEL, 6, 5)

    @patch.object(Transport, "open")
    def test_exact_dispatch_and_replay(self, send):
        send.side_effect = [wire(LIST), wire(OK)]
        self.a.chat("id", "private-input", max_output=5)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(send.call_args.kwargs["body"]["options"], {"num_predict": 5})
        self.assertEqual(self.a.status()["available"], 3)
        self.a.configure(MODEL, 6, 5)
        self.a.reconcile("id", "settle", units=3)
        with self.assertRaises(InvalidRequest):
            self.a.reconcile("id", "settle", units=4)
        with self.assertRaises(InvalidRequest):
            self.a.chat("id", "changed", max_output=1)
        with self.assertRaises(BudgetExceeded):
            self.a.chat("other", "blocked", max_output=3)
        self.assertEqual(send.call_count, 2)
        for _ in range(2):
            self.a.reconcile("id", "reverse")
        self.assertEqual(self.a.status()["available"], 6)
        self.assertNotIn("private-", str(list(self.store.db.iterdump())))

    @patch.object(Transport, "open")
    def test_fail_closed(self, send):
        b = ProjectBudget(self.store, "beta")
        with self.assertRaises(InvalidRequest):
            b.chat("id", "x", max_output=2)
        for model in ("auto", "abc:cloud", "foo-cloud"):
            with self.assertRaises(InvalidRequest):
                b.configure(model, 10, 3)
        for limit in (True, 1.2, 0, -1, 10**20):
            with self.assertRaises(InvalidRequest):
                b.configure(MODEL, limit, 3)
        for key in ("provider", "model", "stream", "fallback", "tools", "retry", "currency"):
            with self.assertRaises(TypeError):
                self.a.chat("id", "x", max_output=2, **{key: True})
        send.assert_not_called()
        send.return_value = wire({"models": [{"name": MODEL, "remote_host": "cloud"}]})
        with self.assertRaises(InvalidRequest):
            self.a.chat("id", "x", max_output=2)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.a.status()["available"], 6)
        self.assertEqual(self.a.status("id")["history"][-1]["op"], "release")

    @patch.object(Transport, "open")
    def test_unknown_and_isolation(self, send):
        for i, data in enumerate([dict(OK, eval_count=None), dict(OK, done=False), dict(OK, eval_count=True),
                                  dict(OK, model="other"), dict(OK, prompt_eval_count=-1),
                                  b'{"done":true,"done":false}', b'{"done":']):
            attempt = str(i)
            send.side_effect = [wire(LIST), wire(data)]
            with self.assertRaises((InvalidRequest, ProviderUnavailable)):
                self.a.chat(attempt, "x", max_output=5)
            self.assertEqual(self.a.status()["held"], 6)
            self.a.reconcile(attempt, "release")
        send.side_effect = [wire(LIST), KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.a.chat("lost", "x", max_output=5)
        b = ProjectBudget(self.store, "beta")
        b.configure(MODEL, 7, 5)
        with self.assertRaises(InvalidRequest):
            b.reconcile("lost", "release")
        self.assertEqual(b.status()["available"], 7)
        self.assertEqual(self.a.status()["held"], 6)
        self.a.reconcile("lost", "settle", units=1)
        self.assertEqual(self.a.status()["used"], 1)

    @patch.object(Transport, "open")
    def test_overrun(self, send):
        send.side_effect = [wire(LIST), wire(dict(OK, eval_count=7))]
        with self.assertRaises(BudgetExceeded):
            self.a.chat("id", "x", max_output=5)
        self.assertEqual(self.a.status()["held"], 8)
        with self.assertRaises(BudgetExceeded):
            self.a.reconcile("id", "settle", units=8)
        self.a.raise_limit(6, 15)
        self.a.raise_limit(6, 15)
        with self.assertRaises(BudgetExceeded):
            self.a.chat("other", "x", max_output=1)
        with self.assertRaises(InvalidRequest):
            self.a.reconcile("id", "settle", units=2)
        self.a.reconcile("id", "settle", units=8)
        self.assertEqual(self.a.status()["available"], 7)

    @patch.object(Transport, "open")
    def test_zero_output_and_atomic_rollback(self, send):
        import sqlite3
        send.side_effect = [wire(LIST), wire(dict(OK, eval_count=0))]
        self.store.db.execute("""CREATE TRIGGER fail AFTER INSERT ON virtual_events
            WHEN NEW.op='settle' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.a.chat("id", "x", max_output=3)
        self.assertEqual(self.a.status()["held"], 4)
        self.store.db.execute("DROP TRIGGER fail")
        self.a.reconcile("id", "settle", units=1)
        self.assertEqual(self.a.status()["used"], 1)
        with self.assertRaises(InvalidRequest):
            self.a.reconcile("id", "release")

    def test_process_crash_and_contention(self):
        script = """
import os,sys
from aicore.budget import ProjectBudget
from aicore.errors import BudgetExceeded,InvalidRequest
from aicore.store import Store
a=ProjectBudget(Store(sys.argv[1]), 'alpha')
try:
    a._reserve(sys.argv[2], 5)
    a._transition(sys.argv[2], 'dispatch')
except (BudgetExceeded,InvalidRequest):
    sys.exit(2)
os._exit(19)
"""
        workers = [subprocess.Popen([sys.executable, "-c", script, str(self.path), str(i%3)])
                   for i in range(6)]
        self.assertEqual(sorted(p.wait(timeout=30) for p in workers), [2]*5+[19])
        row, = self.a.status()["open"]
        self.assertEqual(row["units"], 6)
        self.a.reconcile(row["attempt"], "release")
        self.assertEqual(self.a.status()["held"], 0)
