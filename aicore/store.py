"""SQLite state, shared quota reservation, time-bounded cache and usage ledger.

Reservations happen transactionally before dispatch, even when the request
fails. Counters are provider-global to prevent tenant switching from avoiding
the caller's own configured provider quota. They are NOT vendor billing data.
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .errors import BudgetExceeded


class ProviderCoolingDown(Exception):
    """A cooldown started while this search was waiting for admission."""


class DuplicateAttempt(Exception):
    """A previous request owns this attempt, including after interruption."""


class Store:
    def __init__(self, path: str = ":memory:", *, clock=None):
        self.clock = clock or time.time
        self.path = ":memory:" if str(path) == ":memory:" else str(Path(path).expanduser().resolve())
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.execute("PRAGMA busy_timeout=10000")
            self.db.execute("CREATE TABLE IF NOT EXISTS quotas (provider TEXT NOT NULL, "
                            "kind TEXT NOT NULL, window TEXT NOT NULL, used INTEGER NOT NULL, "
                            "PRIMARY KEY(provider, kind, window))")
            self.db.execute("CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, "
                            "tenant TEXT NOT NULL, provider TEXT NOT NULL, at INTEGER NOT NULL, "
                            "status TEXT NOT NULL)")
            self.db.execute("CREATE INDEX IF NOT EXISTS attempts_tenant_idx ON attempts(tenant,at)")
            self.db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, "
                            "value TEXT NOT NULL, expires INTEGER NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS cooldowns (provider TEXT PRIMARY KEY, "
                            "until INTEGER NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS llm_usage (id TEXT PRIMARY KEY, "
                            "tenant TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, "
                            "input_tokens INTEGER, output_tokens INTEGER, at INTEGER NOT NULL)")

            self.db.execute("CREATE TABLE IF NOT EXISTS signed_catalog ("
                            "scope TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                            "digest TEXT NOT NULL, envelope TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS catalog_refresh ("
                            "scope TEXT PRIMARY KEY, state TEXT NOT NULL)")

    def catalog_schedule(self, scope: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT state FROM catalog_refresh WHERE scope=?", (scope,)).fetchone()
            return json.loads(row[0]) if row else {}

    @contextmanager
    def catalog_update(self, scope: str):
        """Short claim or completion transaction, never held over a fetch."""
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                state = self.catalog_schedule(scope)
                original = state.copy()
                yield state
                if state != original:
                    self.db.execute("INSERT OR REPLACE INTO catalog_refresh(scope,state) VALUES(?,?)",
                                    (scope, json.dumps(state)))
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def catalog_get(self, scope: str) -> dict | None:
        with self.lock:
            row = self.db.execute(
                "SELECT revision,digest,envelope FROM signed_catalog WHERE scope=?", (scope,)
            ).fetchone()
            return dict(row) if row else None

    def catalog_accept(self, scope: str, revision: int, digest: str, envelope: str) -> str:
        # Single atomic upsert; concurrent processes cannot downgrade this row.
        with self.lock:
            changed = self.db.execute(
                "INSERT INTO signed_catalog VALUES(?,?,?,?) "
                "ON CONFLICT(scope) DO UPDATE SET revision=excluded.revision, "
                "digest=excluded.digest,envelope=excluded.envelope "
                "WHERE excluded.revision > signed_catalog.revision",
                (scope, revision, digest, envelope),
            ).rowcount
            if changed:
                return "updated"
            row = self.catalog_get(scope)
            if row and row["revision"] == revision and row["digest"] == digest:
                # Authenticated identical payload may repair a corrupted copy.
                self.db.execute(
                    "UPDATE signed_catalog SET envelope=? WHERE scope=? AND revision=? AND digest=?",
                    (envelope, scope, revision, digest),
                )
                return "unchanged"
            return "rejected"

    def close(self):
        with self.lock:
            self.db.close()

    @staticmethod
    def _window(timestamp: int, kind: str) -> str:
        return time.strftime("%Y-%m-%d" if kind == "day" else "%Y-%m", time.gmtime(timestamp))

    def reserve(self, provider: str, tenant: str, daily_limit: int, monthly_limit: int | None = None,
                *, _attempt_id: str | None = None, _check_cooldown: bool = False) -> str:
        now = int(self.clock())
        windows = [("day", self._window(now, "day"), daily_limit)]
        if monthly_limit is not None:
            windows.append(("month", self._window(now, "month"), monthly_limit))
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if _check_cooldown and self.cooldown(provider):
                    raise ProviderCoolingDown
                # Trusted adapters may bind a durable operation ID. Check inside
                # the same write transaction as the quota and attempt inserts.
                if _attempt_id and self.db.execute("SELECT 1 FROM attempts WHERE id=?", (_attempt_id,)).fetchone():
                    raise DuplicateAttempt("attempt already reserved")
                for kind, window, limit in windows:
                    if limit < 0:
                        raise BudgetExceeded("negative quota configuration")
                    row = self.db.execute("SELECT used FROM quotas WHERE provider=? AND kind=? AND window=?",
                                          (provider, kind, window)).fetchone()
                    if row is not None and row["used"] >= limit or limit == 0:
                        raise BudgetExceeded("local search " + kind + " quota reached for " + provider)
                for kind, window, _ in windows:
                    self.db.execute("INSERT INTO quotas(provider,kind,window,used) VALUES(?,?,?,1) "
                                    "ON CONFLICT(provider,kind,window) DO UPDATE SET used=used+1",
                                    (provider, kind, window))
                attempt = _attempt_id or uuid.uuid4().hex
                self.db.execute("INSERT INTO attempts(id,tenant,provider,at,status) VALUES(?,?,?,?,?)",
                                (attempt, tenant, provider, now, "dispatched"))
                self.db.execute("COMMIT")
                return attempt
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def finish(self, attempt: str, status: str):
        with self.lock:
            self.db.execute("UPDATE attempts SET status=? WHERE id=?", (status[:40], attempt))

    def usage(self, tenant: str | None = None) -> list[dict]:
        with self.lock:
            if tenant is None:
                rows = self.db.execute("SELECT provider,status,COUNT(*) AS calls FROM attempts "
                                       "GROUP BY provider,status ORDER BY provider,status").fetchall()
            else:
                rows = self.db.execute("SELECT provider,status,COUNT(*) AS calls FROM attempts "
                                       "WHERE tenant=? GROUP BY provider,status ORDER BY provider,status",
                                       (tenant,)).fetchall()
        return [dict(row) for row in rows]

    def record_llm(self, tenant: str, provider: str, model: str,
                   input_tokens: int | None, output_tokens: int | None):
        with self.lock:
            self.db.execute("INSERT INTO llm_usage VALUES (?,?,?,?,?,?,?)", (
                uuid.uuid4().hex, tenant, provider, model, input_tokens, output_tokens, int(self.clock())))

    def llm_usage(self, tenant: str | None = None) -> list[dict]:
        sql = ("SELECT provider,model,COUNT(*) AS calls, "
               "SUM(input_tokens) AS input_tokens,SUM(output_tokens) AS output_tokens FROM llm_usage ")
        args = ()
        if tenant is not None:
            sql += "WHERE tenant=? "
            args = (tenant,)
        sql += "GROUP BY provider,model ORDER BY provider,model"
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def cache_get(self, key: str):
        now = int(self.clock())
        with self.lock:
            row = self.db.execute("SELECT value,expires FROM cache WHERE key=?", (key,)).fetchone()
            if row is None:
                return None
            if row["expires"] <= now:
                self.db.execute("DELETE FROM cache WHERE key=? AND expires<=?", (key, now))
                return None
            return json.loads(row["value"])

    def cache_put(self, key: str, value: dict, ttl_seconds: int):
        if ttl_seconds <= 0:
            return
        now = int(self.clock())
        with self.lock:
            self.db.execute(
                "DELETE FROM cache WHERE key IN (SELECT key FROM cache WHERE expires<=? "
                "ORDER BY expires LIMIT 128)", (now,))
            self.db.execute("INSERT INTO cache(key,value,expires) VALUES(?,?,?) ON CONFLICT(key) "
                            "DO UPDATE SET value=excluded.value,expires=excluded.expires",
                            (key, json.dumps(value, ensure_ascii=False),
                             now + ttl_seconds))

    def quota_snapshot(self, provider: str) -> dict:
        now = int(self.clock())
        with self.lock:
            counts = {}
            for kind in ("day", "month"):
                window = self._window(now, kind)
                row = self.db.execute(
                    "SELECT used FROM quotas WHERE provider=? AND kind=? AND window=?",
                    (provider, kind, window)).fetchone()
                counts["used_today" if kind == "day" else "used_this_month"] = (
                    row["used"] if row else 0)
        counts["cooldown_seconds"] = self.cooldown(provider)
        return counts

    def cooldown(self, provider: str) -> int:
        with self.lock:
            row = self.db.execute("SELECT until FROM cooldowns WHERE provider=?", (provider,)).fetchone()
        return max(0, row["until"] - int(self.clock())) if row else 0

    def set_cooldown(self, provider: str, seconds: int, *, until: int | None = None):
        # Round relative waits up. Absolute dates already name a whole UTC second.
        if until is None:
            until = math.ceil(self.clock()) + max(1, seconds)
        until = min(until, (1 << 63) - 1)
        with self.lock:
            self.db.execute("INSERT INTO cooldowns VALUES(?,?) ON CONFLICT(provider) DO UPDATE "
                            "SET until=MAX(cooldowns.until, excluded.until)",
                            (provider, until))
