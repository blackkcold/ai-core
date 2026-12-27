"""Executable specification only. No gateway imports, credentials, prices or money."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
from unittest import TestCase

OPENING = 100  # synthetic units per fixture project
MAX_UNITS = 10**12


class Conflict(ValueError):
    pass


class Insufficient(Exception):
    pass


def balances(db, project):
    held, used = db.execute(
        "SELECT coalesce(sum(held),0), coalesce(sum(used),0) FROM events WHERE project=?",
        (project,)).fetchone()
    return OPENING - held - used, held, used


def transition(db, project, attempt, operation, units=None):
    """Return the original signed deltas on replay. No implicit expiry or retry."""
    if project not in ("alpha", "beta") or type(attempt) is not int or attempt < 1 or attempt > MAX_UNITS:
        raise Conflict
    if operation in ("reserve", "settle"):
        if type(units) is not int or not (int(operation == "reserve") <= units <= MAX_UNITS):
            raise Conflict
    elif operation not in ("uncertain", "release", "reverse") or units is not None:
        raise Conflict

    with db:
        db.execute("BEGIN IMMEDIATE")
        history = db.execute(
            "SELECT op, units, held, used FROM events WHERE project=? AND attempt=? ORDER BY seq",
            (project, attempt)).fetchall()
        for op, original, held, used in history:
            if op == operation:
                if original != units:
                    raise Conflict
                return held, used

        last = history[-1][0] if history else None
        if last is None and operation == "reserve":
            held, used = units, 0
        elif last == "reserve" and operation == "uncertain":
            held, used = 0, 0
        elif last in ("reserve", "uncertain") and operation in ("release", "settle"):
            held, used = -history[0][1], units if operation == "settle" else 0
        elif last == "settle" and operation == "reverse":
            held, used = 0, -history[-1][1]
        else:
            raise Conflict

        if held + used > balances(db, project)[0]:
            raise Insufficient
        db.execute("INSERT INTO events(project,attempt,op,units,held,used) VALUES(?,?,?,?,?,?)",
                   (project, attempt, operation, units, held, used))
        return held, used


class SyntheticReservations(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fixture.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE events(
            seq INTEGER PRIMARY KEY, project TEXT NOT NULL, attempt INTEGER NOT NULL,
            op TEXT NOT NULL, units INTEGER, held INTEGER NOT NULL, used INTEGER NOT NULL,
            UNIQUE(project,attempt,op))""")

    def test_delta_replay_reversal_and_isolation(self):
        db = self.db
        transition(db, "alpha", 1, "reserve", 70)
        transition(db, "beta", 1, "reserve", 100)
        self.assertEqual(transition(db, "alpha", 1, "settle", 30), (-70, 30))
        self.assertEqual(balances(db, "alpha"), (70, 0, 30))
        self.assertEqual(transition(db, "alpha", 1, "reverse"), (0, -30))
        with sqlite3.connect(self.path) as other:
            self.addCleanup(other.close)
            for op, units in (("reserve", 70), ("settle", 30), ("reverse", None)):
                transition(other, "alpha", 1, op, units)
            for op, units in (("reserve", 20), ("settle", 40), ("release", None)):
                with self.assertRaises(Conflict):
                    transition(other, "alpha", 1, op, units)
            self.assertEqual(balances(other, "alpha"), (100, 0, 0))
            self.assertEqual(balances(other, "beta"), (0, 100, 0))
            self.assertEqual(other.execute("SELECT count(*) FROM events").fetchone()[0], 4)

    def test_overage_and_missing_final_usage(self):
        db = self.db
        transition(db, "alpha", 1, "reserve", 30)
        transition(db, "alpha", 2, "reserve", 60)
        transition(db, "alpha", 1, "uncertain")
        with self.assertRaises(Conflict):
            transition(db, "alpha", 1, "settle", None)
        with self.assertRaises(Insufficient):
            transition(db, "alpha", 1, "settle", 41)
        self.assertEqual(balances(db, "alpha"), (10, 90, 0))
        transition(db, "alpha", 2, "release")
        with self.assertRaises(Conflict):
            transition(db, "alpha", 2, "settle", 0)
        transition(db, "alpha", 1, "settle", 41)
        self.assertEqual(balances(db, "alpha"), (59, 0, 41))
        transition(db, "alpha", 3, "reserve", 59)
        transition(db, "alpha", 3, "settle", 0)
        self.assertEqual(balances(db, "alpha"), (59, 0, 41))

    def test_atomic_failure(self):
        db = self.db
        for bad in (0, -1, True, 1.5, "10", MAX_UNITS + 1):
            with self.assertRaises(Conflict):
                transition(db, "alpha", 1, "reserve", bad)
        with self.assertRaises(Conflict):
            transition(db, "beta", 1, "settle", 1)
        transition(db, "alpha", 1, "reserve", 10)
        db.execute("""CREATE TRIGGER fault AFTER INSERT ON events
                      BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            transition(db, "alpha", 1, "settle", 10)
        self.assertEqual(balances(db, "alpha"), (90, 10, 0))
        db.execute("DROP TRIGGER fault")
        transition(db, "alpha", 1, "settle", 10)
        self.assertEqual(balances(db, "alpha"), (90, 0, 10))

    def test_concurrent_reserve_and_duplicate_delivery(self):
        gate = Barrier(8)

        def worker(attempt):
            db = sqlite3.connect(self.path)
            try:
                gate.wait(timeout=10)
                transition(db, "alpha", attempt, "reserve", 60)
                return attempt
            except Insufficient:
                return None
            finally:
                db.close()

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(worker, [1, 2] * 4))
        self.assertEqual(results.count(None), 4)
        self.assertEqual(len(set(results)), 2)
        self.assertEqual(balances(self.db, "alpha"), (40, 60, 0))
