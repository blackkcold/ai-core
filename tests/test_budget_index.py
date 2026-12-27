from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from aicore.budget import ProjectBudget
from aicore.errors import InvalidRequest, BudgetExceeded
from aicore.store import Store
from ci.budget_bench import seed


class BudgetIndex(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "old.db"
        self.expected = seed(self.path, 100)
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.db = self.store.db

    def test_old_connection_and_concurrent_first_open(self):
        old = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(old.close)
        old.execute("SELECT count(*) FROM virtual_events").fetchone()

        def worker(i):
            store = Store(self.path)
            try:
                b = ProjectBudget(store, "a")
                b._reserve("job" + str(i), 5)
                b._transition("job" + str(i), "dispatch")
            finally:
                store.close()

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(worker, range(8)))
        a = ProjectBudget(self.store, "a")
        self.assertEqual(a.audit()["held"], 48)
        old.execute("INSERT INTO virtual_events VALUES(NULL,'a','job0','settle',-6,2,2,1)")
        self.assertEqual(a.audit()["used"], self.expected["a"] + 2)
        self.assertEqual(a.status()["held"], 42)
        old.execute("INSERT INTO virtual_projects VALUES('c','fixture','local-chat-v1',50,5)")
        old.execute("INSERT INTO virtual_events VALUES(NULL,'c','job0','reserve',6,0,NULL,1)")
        self.assertEqual(ProjectBudget(self.store, "c").audit()["held"], 6)
        self.assertEqual(ProjectBudget(self.store, "b").audit()["used"], self.expected["b"])

    def test_interrupted_migration_and_bad_legacy_journal(self):
        with patch("aicore.budget_index.audit", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ProjectBudget(self.store, "a")
        self.assertFalse(self.db.in_transaction)
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='virtual_tail'").fetchone())
        self.db.execute("UPDATE virtual_events SET held=0 WHERE seq=1")
        with self.assertRaises(InvalidRequest):
            ProjectBudget(self.store, "a")
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='virtual_totals'").fetchone())
        self.assertEqual(self.db.execute("SELECT count(*) FROM virtual_events").fetchone()[0], 100)

    def test_mismatch_explicit_rebuild_and_immutability(self):
        a = ProjectBudget(self.store, "a")
        a._reserve("held", 3)
        before = a.status()
        for op in ("UPDATE virtual_events SET used=1", "DELETE FROM virtual_events"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(op)
        self.db.execute("DELETE FROM virtual_totals WHERE project='a'")
        with self.assertRaises(InvalidRequest):
            a._reserve("blocked", 2)
        with self.assertRaises(InvalidRequest):
            a.audit()
        self.assertEqual(a.audit(rebuild=True)["held"], 4)
        self.assertEqual(before, a.status())
        self.db.execute("DELETE FROM virtual_open")
        with self.assertRaises(InvalidRequest):
            a._reserve("blocked", 1)
        with self.assertRaises(InvalidRequest):
            a.status()
        with self.assertRaises(InvalidRequest):
            a.audit()
        a.audit(rebuild=True)
        self.assertEqual(before, a.status())
        self.db.execute("DROP TRIGGER virtual_append_v1")
        with self.assertRaises(InvalidRequest):
            a._reserve("blocked", 2)
        with self.assertRaises(InvalidRequest):
            ProjectBudget(self.store, "a")

    def test_overrun_and_reversal(self):
        a = ProjectBudget(self.store, "a")
        a._reserve("late", 2)
        a._transition("late", "dispatch")
        with self.assertRaises(BudgetExceeded):
            a.reconcile("late", "settle", units=8)
        self.assertEqual(a.audit()["held"], 8)
        with self.assertRaises(BudgetExceeded):
            a._reserve("blocked", 1)
        self.assertEqual(a.status()["open"][0]["reported"], 8)
        a.reconcile("late", "settle", units=8)
        a.reconcile("late", "reverse")
        self.assertEqual(a.audit()["used"], self.expected["a"])
        self.assertEqual(a.status()["open"], [])

    def test_history_independent_work(self):
        # Instruction budget catches accidental scans without depending on wall-clock speed.
        path = self.path.with_name("aged.db")
        seed(path, 10000)
        store = Store(path)
        self.addCleanup(store.close)
        a = ProjectBudget(store, "a")
        store.db.set_progress_handler(lambda: 1, 10000)
        try:
            a._reserve("work", 5)
            a._transition("work", "dispatch")
            a._transition("work", "settle", 4)
            a.status()
        finally:
            store.db.set_progress_handler(None, 0)
        self.assertEqual(a.audit()["held"], 0)
