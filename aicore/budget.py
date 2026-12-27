"""Opt-in virtual units for trusted hosts. No monetary amounts or provider prices."""
from contextlib import contextmanager
import json
import re

from . import budget_index
from .errors import BudgetExceeded, InvalidRequest
from .free import local_is_unmetered
from .llm import ChatGateway, MODEL_PATTERN
from .pricing import unique
from .transport import Transport

UNIT = "local-chat-v1"  # one completed request plus one unit per generated token
PROVIDER = "ollama-local"
BASE = "http://127.0.0.1:11434"
LIMIT = 10**9
MAX_REPORT = 1_000_000


def require(condition):
    if not condition:
        raise InvalidRequest("invalid virtual budget, attempt or transition")


def identifier(value):
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value))
    return value


def amount(value, maximum=LIMIT):
    require(type(value) is int and 1 <= value <= maximum)
    return value


class _DuplicateAttempt(InvalidRequest):
    pass


class ProjectBudget:
    """One durable project. Keep management methods in the trusted operator process."""

    def __init__(self, store, project):
        require(store.path != ":memory:")
        self._project = identifier(project)
        self.store = store
        with self._transaction() as db:
            # Never silently replace missing source tables in a migrated database.
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {"virtual_projects", "virtual_events", "virtual_limits"} & tables:
                budget_index.check({"virtual_projects", "virtual_events"} <= tables)
            if "virtual_totals" in tables or "virtual_open" in tables:
                budget_index.check({"virtual_projects", "virtual_events", "virtual_limits"} <= tables)
            db.execute("""CREATE TABLE IF NOT EXISTS virtual_projects(
                project TEXT PRIMARY KEY, model TEXT NOT NULL, unit TEXT NOT NULL,
                ceiling INTEGER NOT NULL, max_output INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS virtual_limits(
                project TEXT NOT NULL, previous INTEGER NOT NULL, ceiling INTEGER NOT NULL,
                at INTEGER NOT NULL, PRIMARY KEY(project,ceiling))""")
            db.execute("""CREATE TABLE IF NOT EXISTS virtual_events(
                seq INTEGER PRIMARY KEY, project TEXT NOT NULL, attempt TEXT NOT NULL,
                op TEXT NOT NULL, held INTEGER NOT NULL, used INTEGER NOT NULL,
                reported INTEGER, at INTEGER NOT NULL, UNIQUE(project,attempt,op))""")

            budget_index.install(db)

    @property
    def project(self):
        return self._project

    @contextmanager
    def _transaction(self, *, read=False):
        with self.store.lock:
            db = self.store.db
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def configure(self, model, ceiling, max_output):
        """Create once. An identical retry never replenishes consumed units."""
        require(type(model) is str and MODEL_PATTERN.fullmatch(model) and model.lower() != "auto"
                and local_is_unmetered(PROVIDER, model))
        amount(ceiling)
        amount(max_output, 8192)
        with self._transaction() as db:
            values = (self.project, model, UNIT, ceiling, max_output)
            db.execute("INSERT OR IGNORE INTO virtual_projects VALUES(?,?,?,?,?)", values)
            require(tuple(self._policy(db)) == values)

    def raise_limit(self, previous, ceiling):
        """Explicit absolute ceiling increase. Stale updates never add credits."""
        require(amount(previous) < amount(ceiling))
        with self._transaction() as db:
            current = self._policy(db)["ceiling"]
            require(current in (previous, ceiling))
            if current == ceiling:
                return
            db.execute("INSERT INTO virtual_limits VALUES(?,?,?,?)",
                       (self.project, previous, ceiling, int(self.store.clock())))
            db.execute("UPDATE virtual_projects SET ceiling=? WHERE project=?", (ceiling, self.project))

    def _policy(self, db):
        row = db.execute("SELECT * FROM virtual_projects WHERE project=?", (self.project,)).fetchone()
        require(row and row["unit"] == UNIT)
        return row

    def _balance(self, db):
        row = self._policy(db)
        held, used = budget_index.totals(db, self.project)
        return {**dict(row), "provider": PROVIDER, "held": held, "used": used,
                "available": row["ceiling"] - held - used}

    def audit(self, *, rebuild=False):
        require(type(rebuild) is bool)
        with self._transaction(read=not rebuild) as db:
            budget_index.guard(db)
            return budget_index.audit(db, self._policy(db), rebuild=rebuild)

    def status(self, attempt=None):
        with self._transaction(read=True) as db:
            result = self._balance(db)
            if attempt is not None:
                rows = db.execute("""SELECT * FROM virtual_events WHERE project=? AND attempt=?
                    ORDER BY seq""", (self.project, identifier(attempt)))
                result["history"] = [dict(r) for r in rows]
            else:
                opened = budget_index.pending(db, self.project)
                budget_index.check(sum(u for u, _ in opened.values()) == result["held"])
                result["open"] = [{"attempt": a, "units": u, "reported": r}
                                  for a, (u, r) in opened.items()]
                result["increases"] = [dict(r) for r in db.execute(
                    "SELECT previous,ceiling,at FROM virtual_limits WHERE project=? ORDER BY ceiling",
                    (self.project,))]
            return result

    def _record(self, db, attempt, op, held=0, used=0, reported=None):
        db.execute("""INSERT INTO virtual_events(project,attempt,op,held,used,reported,at)
            VALUES(?,?,?,?,?,?,?)""", (self.project, attempt, op, held, used, reported,
                                       int(self.store.clock())))

    def _reserve(self, attempt, maximum, *, expected_model=None):
        identifier(attempt)
        with self._transaction() as db:
            balance = self._balance(db)
            require(expected_model is None or balance["model"] == expected_model)
            require(amount(maximum, 8192) <= balance["max_output"])
            if db.execute("SELECT 1 FROM virtual_events WHERE project=? AND attempt=?",
                          (self.project, attempt)).fetchone():
                conflict = _DuplicateAttempt if expected_model is not None else InvalidRequest
                raise conflict("attempt already exists, inspect its history")
            if db.execute("""SELECT 1 FROM virtual_events e WHERE project=? AND op='overrun'
                    AND NOT EXISTS (SELECT 1 FROM virtual_events WHERE project=? AND op='settle'
                                    AND attempt=e.attempt)""",
                          (self.project, self.project)).fetchone():
                raise BudgetExceeded("reconcile virtual overrun first")
            if maximum + 1 > balance["available"]:
                raise BudgetExceeded("virtual project budget exhausted")
            self._record(db, attempt, "reserve", maximum + 1)
            return balance["model"]

    def _transition(self, attempt, op, units=None):
        identifier(attempt)
        with self._transaction() as db:
            balance = self._balance(db)
            events = db.execute("""SELECT * FROM virtual_events WHERE project=? AND attempt=?
                ORDER BY seq""", (self.project, attempt)).fetchall()
            require(events)
            last = events[-1]
            if op == "settle":
                amount(units, MAX_REPORT)
            else:
                require(units is None)
            for event in events:
                if event["op"] == op:
                    require(op != "dispatch" and event["reported"] == units)
                    return
            held = sum(e["held"] for e in events)
            if op == "dispatch" and last["op"] == "reserve":
                self._record(db, attempt, op)
            elif op == "release" and last["op"] in ("reserve", "dispatch"):
                self._record(db, attempt, op, -held)
            elif op == "settle" and last["op"] in ("dispatch", "overrun"):
                if last["op"] == "overrun":
                    require(units == last["reported"])
                if units <= held and (last["op"] == "dispatch" or balance["used"] + units <= balance["ceiling"]):
                    self._record(db, attempt, op, -held, units, units)
                    return
                if last["op"] == "dispatch" and units > held:
                    # A response outside its frozen bound requires explicit review.
                    self._record(db, attempt, "overrun", units - held, reported=units)
            elif op == "reverse" and last["op"] == "settle":
                self._record(db, attempt, op, used=-last["used"])
            else:
                raise InvalidRequest("conflicting virtual budget transition")
        if op == "settle":
            raise BudgetExceeded("overrun held for reconciliation")

    def reconcile(self, attempt, operation, *, units=None):
        """Operator only, after stopping workers and verifying external evidence."""
        require(operation in ("settle", "release", "reverse"))
        self._transition(attempt, operation, units)

    def chat(self, attempt, prompt, *, max_output):
        return self._chat(attempt, prompt, max_output=max_output)

    def _chat(self, attempt, prompt, *, max_output, guard=None):
        require(type(prompt) is str and prompt.strip() and len(prompt) <= 65536)
        model = self._reserve(attempt, max_output, expected_model=guard.model if guard else None)
        transport = None
        try:
            if guard:
                guard.reserved = True
                guard.check()
            transport = _LocalCall(self, attempt, model, max_output, guard)
            gateway = ChatGateway(self.store, transport)
            result = gateway.chat({"provider": PROVIDER, "model": model, "max_tokens": max_output,
                                   "messages": [{"role": "user", "content": prompt}]},
                                  tenant=self.project, exact_local=True)
        except BaseException:
            # Only release if no inference dispatch could have occurred.
            if transport is None or not transport.started:
                self._transition(attempt, "release")
            raise
        require(transport.completed)
        self._transition(attempt, "settle", 1 + result["usage"]["completion_tokens"])
        return result


class _LocalCall(Transport):
    """One exact local call, without environment proxies, redirects or stream retries."""

    def __init__(self, budget, attempt, model, maximum, guard=None):
        self.guard = guard
        super().__init__(use_proxy=False)
        self.budget, self.attempt = budget, attempt
        self.model, self.maximum = model, maximum
        self.started = self.completed = False

    def request_json(self, method, url, **options):
        require(not self.started)
        if method == "GET":
            require(url == BASE + "/api/tags")
            if self.guard:
                self.guard.before(options, "discovery")
            listing = super().request_json(method, url, observe_json=_strict, **options)
            rows = listing.get("models")
            require(type(rows) is list)
            matches = [r for r in rows if type(r) is dict and self.model in
                       (r.get("name"), r.get("model"), r.get("id"))]
            require(len(matches) == 1 and not any(matches[0].get(k) for k in
                    ("remote_host", "remote_model", "remoteHost", "remoteModel")))
            return listing
        body = options["body"]
        require(method == "POST" and url == BASE + "/api/chat" and body["model"] == self.model
                and body["stream"] is False and body["options"] == {"num_predict": self.maximum})
        self.budget._transition(self.attempt, "dispatch")
        if self.guard:
            self.guard.before(options, "dispatch")
        self.started = True
        data = super().request_json(method, url, observe_json=_strict, **options)
        require(data.get("done") is True and data.get("model") == self.model and not data.get("error")
                and isinstance(data.get("message"), dict) and data["message"].get("role") == "assistant")
        for key in ("prompt_eval_count", "eval_count"):
            require(type(data.get(key)) is int and 0 <= data[key] < MAX_REPORT)
        if self.guard:
            self.guard.observe(data)
        self.completed = True
        return data


def _strict(payload):
    json.loads(payload, object_pairs_hook=unique)
