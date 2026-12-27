"""Opt-in, tenant-scoped shadow events. No balances, quota mutations or backfill."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
import re
import sqlite3
from pathlib import Path

from .pricing import Route, check, estimate, freeze, money
from .store import Store


def _ids(tenant, event):
    check(type(tenant) is str and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", tenant))
    check(type(event) is str and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", event))


class ShadowLedger:
    """Explicit lifecycle for trusted integrations. Persist only identifiers and meters."""

    def __init__(self, store: Store):
        self.store = store
        with store.lock:
            store.db.execute("CREATE TABLE IF NOT EXISTS shadow_events (tenant TEXT, event TEXT, "
                             "started INTEGER NOT NULL, snapshot TEXT NOT NULL, outcome TEXT, "
                             "PRIMARY KEY(tenant,event))")

    def begin(self, tenant: str, event: str, route: Route) -> bool:
        """False indicates a replay. Never dispatch a second time for that ID."""
        _ids(tenant, event)
        check(type(route) is Route)
        now = int(self.store.clock())
        snap = freeze(route, datetime.fromtimestamp(now, timezone.utc).date())
        with self.store.lock:
            db = self.store.db
            changed = db.execute("INSERT INTO shadow_events VALUES(?,?,?,?,NULL) "
                                 "ON CONFLICT(tenant,event) DO NOTHING",
                                 (tenant, event, now, json.dumps(snap))).rowcount
            if not changed:
                check(json.loads(self._row(tenant, event)["snapshot"])["route"] == asdict(route))
            return bool(changed)

    def _row(self, tenant, event):
        row = self.store.db.execute("SELECT snapshot,outcome FROM shadow_events "
                                    "WHERE tenant=? AND event=?", (tenant, event)).fetchone()
        check(row is not None)
        return row

    def finish(self, tenant: str, event: str, status: str, usage: dict | None = None,
               *, reported_usd: str | None = None) -> dict:
        """A missing terminal report stays unresolved. Only identical terminal replays succeed."""
        _ids(tenant, event)
        check(status in ("success", "failed", "cancelled"))
        if reported_usd is not None:
            money(reported_usd)
        with self.store.lock:
            snap = json.loads(self._row(tenant, event)["snapshot"])
            result = estimate(snap, {} if usage is None else usage)
            if status != "success":
                result = {"status": "unknown", "reason": status, "amount": None}
            outcome = {"terminal": status, "usage": usage, "estimate": result,
                       "provider_reported_usd": reported_usd, "authoritative": False}
            return self._commit(tenant, event, outcome)

    def _commit(self, tenant, event, outcome):
        """First terminal outcome wins across connections, including adapter observations."""
        _ids(tenant, event)
        with self.store.lock:
            encoded = json.dumps(outcome, sort_keys=True)
            self.store.db.execute("UPDATE shadow_events SET outcome=? WHERE tenant=? AND event=? "
                                  "AND outcome IS NULL", (encoded, tenant, event))
            check(self._row(tenant, event)["outcome"] == encoded)
            return outcome

    def usage(self, tenant: str):
        with self.store.lock:
            return _usage(self.store.db, tenant)


def _usage(db, tenant):
    _ids(tenant, "query")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shadow_events'").fetchone():
        return []
    rows = db.execute("SELECT event,started,snapshot,outcome FROM shadow_events WHERE tenant=? "
                      "ORDER BY started DESC,event LIMIT 100", (tenant,))
    return [{"event": e, "started": ts, "snapshot": json.loads(s),
             "outcome": json.loads(o) if o else {"terminal": "pending", "authoritative": False}}
            for e, ts, s, o in rows]


def read_usage(path, tenant):
    """Read without initializing a store or migrating historical usage."""
    _ids(tenant, "query")
    file = Path(path).expanduser().resolve()
    if not file.exists():
        return []
    db = sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
    try:
        return _usage(db, tenant)
    finally:
        db.close()
