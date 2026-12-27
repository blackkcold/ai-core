"""Daily review only. Use a dedicated disposable state file, never a gateway DB."""
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import hashlib
import json
from pathlib import Path
import sys

from aicore.price_candidates import catalog
from aicore.price_discovery import _refresh
from aicore.store import Store


def decimal_or_none(value):
    return Decimal(value) if value is not None else None


def per_million(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return format((Decimal(value) * 1_000_000).normalize(), "f")


def project(models, tracked):
    # Keep ID + price fingerprint for diffs. Retain amounts only for selected routes.
    result = {}
    for model, row in models.items():
        rates = {k: per_million(v) if k != "request" else v
                 for k, v in row.items() if k != "context_length"}
        pair = {"input": rates["prompt"], "output": rates["completion"]}
        result[model] = {"hash": hashlib.sha256(json.dumps(rates, sort_keys=True).encode()).hexdigest(),
                         "unknown": None in pair.values(), "sample": pair if model in tracked else None}
    return result


def review(store):
    book = catalog(datetime.fromtimestamp(store.clock(), timezone.utc).date())
    scope = "review:text:v1"
    tracked = {r["model"] for r in book["rows"] if r["provider"] == "openrouter"}
    before = snapshot(store, scope)
    result = _refresh(store, scope, lambda models: project(models, tracked))
    after = snapshot(store, scope)
    fresh = result["status"] in ("updated", "unchanged", "not_modified")
    # Only compare two accepted snapshots. Never replay prior deltas on a failed run.
    delta = result.pop("diff")
    if fresh and before:
        delta["changed"] = sorted(k for k in before.keys() & after.keys()
                                  if before[k]["hash"] != after[k]["hash"])
    samples = []
    direct = []
    for row in book["rows"]:
        if row["provider"] != "openrouter":
            direct.append({**row, "status": "manual_review_due" if row["stale"] else "manual", "requests": 0})
            continue
        model = row["model"]
        pair = after.get(model, {}).get("sample")
        drift = None if not pair or not fresh else any(
            decimal_or_none(pair[k]) != decimal_or_none(row[k]) for k in ("input", "output"))
        samples.append({"model": model, "last_good": pair, "differs_from_repo": drift,
                        "missing_from_page": model not in after if fresh else None})
    result.update(source="https://openrouter.ai/api/v1/models?output_modalities=text&limit=1000",
                  baseline_available=bool(before), samples=samples,
                  unknown=sum(row["unknown"] for row in after.values()) if after else None,
                  changes={key: {"count": len(delta.get(key, [])), "first_20": delta.get(key, [])[:20]}
                           for key in ("added", "missing", "changed")} if fresh and before else None)
    return {"schema_version": 1, "revision": book["revision"], "as_of": book["as_of"],
            "unit": book["unit"], "direct": direct, "openrouter": result}


def snapshot(store, scope):
    with store.lock:
        if not store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='price_discovery'").fetchone():
            return {}
        row = store.db.execute("SELECT state FROM price_discovery WHERE scope=?", (scope,)).fetchone()
        return json.loads(row[0]).get("models", {}) if row else {}


if __name__ == "__main__":
    db = Store(sys.argv[1])
    try:
        report = review(db)
    finally:
        db.close()
    Path(sys.argv[2]).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    router = report["openrouter"]
    print(router["status"], router["requests"], "requests", router["count"], "last-good models")
    if router["status"] in ("rejected", "superseded"):
        sys.exit(1)
