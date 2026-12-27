"""One public, uncredentialed text-model page per TTL. Candidates never become rates."""
import hashlib
import json
import re

from .errors import UpstreamError
from .pricing import check, unique
from .registry import get_provider
from .transport import Transport

TTL = 86400
PAGE = 1000
SCOPE = "openrouter:text:v1"
LIMIT = 8_000_000


def parse_page(raw):
    check(len(raw) <= LIMIT)
    doc = json.loads(raw, object_pairs_hook=unique)
    rows = doc["data"]
    check(type(rows) is list and 0 < len(rows) < PAGE)
    check(not any(doc.get(k) for k in ("next", "next_page", "next_cursor", "has_more", "error")))
    check(type(doc.get("total_count")) is int and doc["total_count"] == len(rows))
    check(doc["links"]["next"] is None and doc.get("total", len(rows)) == len(rows))
    result = {}
    for row in rows:
        model = row["id"]
        check(type(model) is str and re.fullmatch(r"[A-Za-z0-9_./:+~-]{1,200}", model))
        check(model not in result)
        pricing = row["pricing"]
        check(type(pricing) is dict and {"prompt", "completion"} <= pricing.keys())
        entry = {}
        for key in ("prompt", "completion", "input_cache_read", "input_cache_write", "internal_reasoning", "request"):
            value = pricing.get(key)
            if value is None or value == "-1":
                entry[key] = None
            else:
                check(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,32})?", value))
                entry[key] = value
        context = row.get("context_length")
        check(context is None or (type(context) is int and 0 <= context <= 10**12))
        result[model] = {**entry, "context_length": context}
    return result


def _get(headers):
    base = get_provider("openrouter").models_url
    check(base == "https://openrouter.ai/api/v1/models")
    url = base + "?output_modalities=text&limit=1000"
    with Transport().open("GET", url, headers=headers, timeout=20) as response:
        check(response.status == 200 and "next" not in response.headers.get("Link", "").lower())
        return response.read(LIMIT + 1), response.headers


def _report(state, now, status, calls, scope=SCOPE):
    checked = state.get("checked")
    return {"status": status, "requests": calls, "scope": scope, "candidate_only": True,
            "coverage": "one text page checked against total_count, other modalities excluded",
            "checked": checked, "stale": checked is None or now < checked or now - checked >= TTL,
            "next_attempt": state["next"], "digest": state.get("digest"),
            "count": len(state.get("models", {})), "diff": state.get("diff", {})}


def refresh(store):
    return _refresh(store, SCOPE, lambda models: models)


def _refresh(store, scope, project):
    """Reserve the request before I/O. A crash spends the slot, never retries."""
    with store.lock:
        db = store.db
        db.execute("CREATE TABLE IF NOT EXISTS price_discovery (scope TEXT PRIMARY KEY, state TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        try:
            now = int(store.clock())
            row = db.execute("SELECT state FROM price_discovery WHERE scope=?", (scope,)).fetchone()
            state = json.loads(row[0]) if row else {"next": 0}
            allowed = now >= state["next"]
            if allowed:
                state["next"] = now + TTL
                lease = json.dumps(state)
                db.execute("INSERT OR REPLACE INTO price_discovery VALUES (?,?)", (scope, lease))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    if not allowed:
        return _report(state, now, "deferred", 0, scope)
    headers = {k: v for k, v in state.get("validators", {}).items()
               if k in ("If-None-Match", "If-Modified-Since") and re.fullmatch(r"[ -~]{1,256}", v)}
    old = state.get("models", {})
    try:
        try:
            raw, meta = _get(headers)
        except UpstreamError as exc:
            if exc.status_code != 304 or not headers or not old:
                raise
            status = "not_modified"
            state["diff"] = {}
        else:
            models = project(parse_page(raw))
            digest = hashlib.sha256(json.dumps(models, sort_keys=True).encode()).hexdigest()
            validators = {}
            for key, target in (("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since")):
                value = meta.get(key)
                if value and re.fullmatch(r"[ -~]{1,256}", value):
                    validators[target] = value
            diff = {"added": sorted(models.keys() - old.keys()),
                    "missing": sorted(old.keys() - models.keys()),
                    "changed": sorted(k for k in old.keys() & models.keys() if old[k] != models[k])}
            status = "unchanged" if digest == state.get("digest") else "updated"
            state.update(models=models, digest=digest, validators=validators, diff=diff)
        state.update(checked=now, failures=0)
    except Exception:
        state["failures"] = min(3, state.get("failures", 0) + 1)
        state["next"] = now + TTL * 2 ** (state["failures"] - 1)
        status = "rejected"
    with store.lock:
        changed = db.execute("UPDATE price_discovery SET state=? WHERE scope=? AND state=?",
                             (json.dumps(state), scope, lease)).rowcount
    return _report(state, now, status if changed else "superseded", 1, scope)


def candidates(store):
    with store.lock:
        db = store.db
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='price_discovery'").fetchone():
            return None
        row = db.execute("SELECT state FROM price_discovery WHERE scope=?", (SCOPE,)).fetchone()
    if row:
        state = json.loads(row[0])
        return {**_report(state, int(store.clock()), "cached", 0),
                "units": "USD per token except request (USD per request), context_length in tokens",
                "models": state.get("models", {})}
