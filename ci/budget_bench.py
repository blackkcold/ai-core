"""Synthetic ledger benchmark. Run from the checkout with python -m ci.budget_bench."""
from collections import Counter
import json
import math
import multiprocessing as mp
from pathlib import Path
import sqlite3
import tempfile
from time import perf_counter as now, sleep

from aicore.budget import ProjectBudget
from aicore.store import Store


def seed(path, size):
    # v1.12 schema, 80/20 projects, reserve -> dispatch -> settle, occasional reversal.
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE virtual_projects(project TEXT PRIMARY KEY, model TEXT NOT NULL,
            unit TEXT NOT NULL, ceiling INTEGER NOT NULL, max_output INTEGER NOT NULL);
        CREATE TABLE virtual_events(seq INTEGER PRIMARY KEY, project TEXT NOT NULL,
            attempt TEXT NOT NULL, op TEXT NOT NULL, held INTEGER NOT NULL,
            used INTEGER NOT NULL, reported INTEGER, at INTEGER NOT NULL,
            UNIQUE(project,attempt,op));
    """)
    expected = Counter()
    for project in ("a", "b"):
        db.execute("INSERT INTO virtual_projects VALUES(?, 'fixture', 'local-chat-v1', 10000000, 32)",
                   (project,))
    total = 0
    for i in range(size):
        if total == size:
            break
        p = "b" if i % 5 == 4 else "a"
        ops = [("reserve", 9, 0, None), ("dispatch", 0, 0, None), ("settle", -9, 4, 4)]
        if i % 3 == 0:
            ops.append(("reverse", 0, -4, None))
        for op, held, used, reported in ops:
            db.execute("INSERT INTO virtual_events VALUES(NULL,?,?,?,?,?,?,?)",
                       (p, str(i), op, held, used, reported, 1700000000 + total))
            expected[p] += used
            total += 1
    assert total == size
    db.commit()
    db.close()
    return expected


def worker(path, index, count, gate, queue):
    store = Store(path)
    project = "b" if index == 2 else "a"
    b = ProjectBudget(store, project)
    samples = []
    gate.wait(timeout=60)
    start = now()
    for i in range(count):
        attempt = f"run-{index}-{i}"
        if index == 3:
            ops = [("poll", b.status, ())]
        else:
            ops = [("reserve", b._reserve, (attempt, 8)),
                   ("dispatch", b._transition, (attempt, "dispatch")),
                   ("settle", b._transition, (attempt, "settle", 4))]
        for name, fn, args in ops:
            t = now()
            try:
                fn(*args)
            except sqlite3.OperationalError as exc:
                samples.append((exc.sqlite_errorname, (now()-t)*1000))
                break
            samples.append((name, (now()-t)*1000))
        if index == 3:
            sleep(.002)
    queue.put((index, start, now(), samples))
    store.close()


def stats(values):
    values = sorted(values)
    return [len(values)] + [round(values[math.ceil(len(values)*q)-1], 4) for q in (.5, .95, 1)]


def trial(size, workers):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bench.db"
        expected = seed(path, size)
        store = Store(path)
        start = now()
        for p in ("a", "b"):
            ProjectBudget(store, p).status()
        init = now()-start
        store.close()
        ctx = mp.get_context("spawn")
        gate, queue = ctx.Barrier(workers), ctx.Queue()
        jobs = [ctx.Process(target=worker, args=(path, i, 50, gate, queue)) for i in range(workers)]
        for job in jobs:
            job.start()
        rows = [queue.get(timeout=180) for _ in jobs]
        for job in jobs:
            job.join()
            assert job.exitcode == 0
        seconds = max(r[2] for r in rows if r[0] != 3) - min(r[1] for r in rows)
        samples = [item for r in rows for item in r[3]]
        counts = Counter(name for name, _ in samples)
        store = Store(path)
        for p in ("a", "b"):
            expected[p] += 4 * sum(op == "settle" for i, _, _, data in rows
                                   if (i == 2) == (p == "b") for op, _ in data)
            state = ProjectBudget(store, p).status()
            replay = tuple(store.db.execute("SELECT coalesce(sum(held),0), coalesce(sum(used),0) "
                                            "FROM virtual_events WHERE project=?", (p,)).fetchone())
            assert replay == (state["held"], state["used"]) == (0, expected[p])
            assert state["available"] == 10000000 - expected[p] and not state["open"]
        store.close()
        return dict(events=size, processes=workers, init_ms=round(init*1000, 2),
                    attempts_s=round(counts["settle"]/seconds, 1),
                    ms={name: stats(t for op, t in samples if op == name) for name in counts},
                    secondary_ms=stats(t for i, _, _, data in rows if i == 2
                                       for op, t in data if op == "reserve") if workers > 1 else None)


if __name__ == "__main__":
    for size in (0, 10000, 100000):
        for workers in (1, 4):
            for repeat in range(2):
                print(json.dumps(trial(size, workers)), flush=True)
