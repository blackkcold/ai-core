"""Read-only observations. Nothing in this file configures routes or quotes."""
from datetime import date, datetime, timezone
from importlib.resources import files
import json
import re

from .pricing import check, money, unique
from .registry import get_provider


def validate(doc):
    check(set(doc) == {"schema_version", "revision", "coverage", "capability", "unit", "rows"})
    check(type(doc["schema_version"]) is int and doc["schema_version"] == 1)
    check(type(doc["revision"]) is int and doc["revision"] > 0)
    check(doc["coverage"] == "selected" and doc["capability"] == "chat")
    check(doc["unit"] == "USD per million text tokens")
    check(type(doc["rows"]) is list and doc["rows"])
    seen = set()
    for row in doc["rows"]:
        check(set(row) == {"provider", "model", "scope", "source", "checked", "effective", "input", "output"})
        provider, model = row["provider"], row["model"]
        check(provider in ("openai", "deepseek", "gemini", "openrouter"))
        entry = get_provider(provider)
        source = {"openai": "https://developers.openai.com/api/docs/pricing",
                  "openrouter": entry.models_url}.get(provider, entry.pricing)
        check(row["source"] == source and row["effective"] is None)
        check(type(model) is str and re.fullmatch(r"[A-Za-z0-9_./:+~-]{1,200}", model))
        check((provider, model) not in seen)
        seen.add((provider, model))
        check(type(row["scope"]) is str and 0 < len(row["scope"].strip()) <= 160)
        try:
            check(date.fromisoformat(row["checked"]).isoformat() == row["checked"])
        except (ValueError, TypeError):
            check(False)
        for key in ("input", "output"):
            if row[key] is not None:
                money(row[key])


def catalog(today=None):
    today = today or datetime.now(timezone.utc).date()
    doc = json.loads(files("aicore").joinpath("price_candidates.json").read_bytes(), object_pairs_hook=unique)
    validate(doc)
    for row in doc["rows"]:
        age = (today - date.fromisoformat(row["checked"])).days
        row["stale"] = not 0 <= age < (1 if row["provider"] == "openrouter" else 30)
    return {**doc, "as_of": today.isoformat(), "candidate_only": True, "requests": 0}
