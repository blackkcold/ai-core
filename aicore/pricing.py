"""Reviewed offline rates only. The discovery cache has no path into this module."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Context, Decimal, localcontext
from importlib.resources import files
import json
import re
from urllib.parse import urlsplit

from .errors import InvalidRequest
from .registry import get_provider

TOKEN = ("input", "output", "cache_read", "cache_write", "reasoning")
UNITS = {**dict.fromkeys(TOKEN, 1_000_000), "requests": 1, "images": 1, "tools": 1}
MAX = 10**12


def check(ok):
    if not ok:
        raise InvalidRequest("invalid price, route or usage")


def money(value):
    # Lexical bound before conversion, including very large exponents.
    check(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,18})?", value))
    return Decimal(value)


def count(value):
    check(type(value) is int and 0 <= value <= MAX)
    return value


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    tier: str
    capability: str = "chat"
    region: str = "global"
    currency: str = "USD"

    def __post_init__(self):
        for value in asdict(self).values():
            check(type(value) is str and re.fullmatch(r"[a-zA-Z0-9_./:+-]{1,180}", value))
        check(self.region in get_provider(self.provider).regions)
        check(self.capability in ("chat", "image.generate", "tool") and self.currency == "USD")


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs))
    return obj


def validate(book):
    check(isinstance(book, dict) and set(book) == {"schema_version", "revision", "rows", "units_per_rate"})
    check(book["units_per_rate"] == UNITS and all(type(n) is int for n in book["units_per_rate"].values()))
    check(count(book["schema_version"]) == 1 and count(book["revision"]) > 0)
    check(type(book["rows"]) is list and 0 < len(book["rows"]) <= 1000)
    groups = {}
    fields = set(Route.__annotations__)
    for row in book["rows"]:
        check(isinstance(row, dict) and set(row) == fields | {
            "effective_from", "expires", "verified_at", "source", "min_input", "max_input", "rates"})
        route = Route(**{k: row[k] for k in fields})
        for key in ("effective_from", "expires", "verified_at"):
            check(type(row[key]) is str and date.fromisoformat(row[key]).isoformat() == row[key])
        start, end = row["effective_from"], row["expires"]
        check(row["verified_at"] <= start < end)
        check(type(row["source"]) is str)
        url = urlsplit(row["source"])
        check(url.scheme == "https" and url.hostname and url.username is None)
        lo = count(row["min_input"])
        hi = MAX if row["max_input"] is None else count(row["max_input"])
        check(lo <= hi)
        for a, b, x, y in groups.setdefault(route, []):
            check(end <= a or b <= start or hi < x or y < lo)
        groups[route].append((start, end, lo, hi))
        check(isinstance(row["rates"], dict) and row["rates"].keys() == UNITS.keys())
        for value in row["rates"].values():
            if value is not None:
                money(value)
    return book


def pricebook():
    raw = files("aicore").joinpath("pricebook.json").read_text(encoding="utf-8")
    return validate(json.loads(raw, object_pairs_hook=unique))


def freeze(route: Route, day: date):
    book = pricebook()
    key = asdict(route)
    rows = [r for r in book["rows"] if all(r[k] == v for k, v in key.items())]
    when = day.isoformat()
    active = [r for r in rows if r["effective_from"] <= when < r["expires"]]
    return {"route": key, "revision": book["revision"], "as_of": when,
            "rows": active, "reason": None if active else ("outside_window" if rows else "no_price")}


def estimate(snapshot, usage):
    """Totals include cached and reasoning tokens. Split subsets exactly once."""
    check(type(usage) is dict and usage.keys() <= UNITS.keys())
    units = {k: count(v) for k, v in usage.items()}
    cap = snapshot["route"]["capability"]
    required = {"chat": {"input", "output", "cache_read", "cache_write"},
                "image.generate": {"images"}, "tool": {"tools"}}[cap]
    unknown = {"status": "unknown", "amount": None}
    if not required <= units.keys() or not any(units.values()):
        return dict(unknown, reason="missing_usage")
    total = units.get("input", 0)
    check(units.get("cache_read", 0) + units.get("cache_write", 0) <= total)
    check(units.get("reasoning", 0) <= units.get("output", 0))
    if cap != "chat":
        check(units["images" if cap == "image.generate" else "tools"] > 0)
    if snapshot["reason"]:
        return dict(unknown, reason=snapshot["reason"])
    row = next((r for r in snapshot["rows"] if r["min_input"] <= total and
                (r["max_input"] is None or total <= r["max_input"])), None)
    if not row:
        return dict(unknown, reason="context")
    units["input"] = total - units.get("cache_read", 0) - units.get("cache_write", 0)
    units["output"] = units.get("output", 0) - units.get("reasoning", 0)
    with localcontext(Context(prec=64)):
        amount = Decimal(0)
        for k, n in units.items():
            if n:
                rate = row["rates"][k]
                if rate is None:
                    return dict(unknown, reason="unpriced_" + k)
                amount += money(rate) * n / UNITS[k]
        return {"status": "estimate", "amount": format(amount, "f"), "source": row["source"]}


def quote(route: Route, usage: dict):
    snap = freeze(route, datetime.now(timezone.utc).date())
    return {**estimate(snap, usage), "route": snap["route"], "revision": snap["revision"],
            "as_of": snap["as_of"], "authoritative": False}
