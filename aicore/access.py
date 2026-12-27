"""Offline evidence annotations. No dispatch, account queries or snapshot imports."""
from datetime import date, datetime, timezone
from importlib.resources import files
import json
import os
from urllib.parse import urlsplit

from .errors import InvalidRequest
from .free import LOCAL_PROVIDERS, free_cloud_route
from .images import capabilities
from .registry import list_providers
from .search import list_search_providers

REVIEW_DAYS = 60
_FIELDS = {"provider", "capability", "model", "access", "lifecycle", "verified_at",
           "eligibility", "data_policy", "quota", "sources"}
_ACCESS = {"local", "zero_price_route", "conditional_tier", "public", "trial", "metered", "unknown"}


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 1024 and value.isprintable() and value.strip()


def _check(condition):
    if not condition:
        raise InvalidRequest("invalid bundled access evidence")


def _validate(doc):
    _check(isinstance(doc, dict) and set(doc) == {"schema_version", "records"})
    _check(type(doc["schema_version"]) is int and doc["schema_version"] == 1)
    _check(isinstance(doc["records"], list) and 1 <= len(doc["records"]) <= 200)
    seen = set()
    for r in doc["records"]:
        _check(isinstance(r, dict) and set(r) == _FIELDS)
        _check(all(_text(r[k]) for k in _FIELDS - {"quota", "sources", "model"}))
        _check(r["model"] is None or _text(r["model"]))
        key = (r["provider"], r["capability"], r["model"])
        _check(key not in seen)
        seen.add(key)
        _check(r["capability"] in {"chat", "image.generate", "search"})
        _check(r["access"] in _ACCESS and r["lifecycle"] in {"documented", "deprecated"})
        _check(r["access"] != "zero_price_route" or free_cloud_route(r["provider"], r["model"]))
        _check(r["access"] != "local" or r["provider"] in LOCAL_PROVIDERS)
        _check(r["lifecycle"] != "deprecated" or r["access"] == "unknown")
        q = r["quota"]
        _check(isinstance(q, dict) and set(q) == {"unit", "amount", "period", "reset"})
        _check(all(_text(q[k]) for k in ("unit", "period", "reset")))
        _check(q["amount"] is None or (type(q["amount"]) is int and q["amount"] > 0))
        _check(isinstance(r["sources"], list) and 1 <= len(r["sources"]) <= 8)
        try:
            _check(date.fromisoformat(r["verified_at"]).isoformat() == r["verified_at"])
            for source in r["sources"]:
                _check(_text(source))
                url = urlsplit(source)
                _check(url.scheme == "https" and url.hostname and not url.username and not url.password)
        except ValueError:
            raise InvalidRequest("invalid evidence date or source") from None
    return doc["records"]


def _binding(row):
    """Derive integration and credential names only from installed adapters."""
    provider = row["provider"]
    if row["capability"] == "search":
        for item in list_search_providers():
            if item["id"] == provider:
                return "search", item["env"]
    elif row["capability"] == "image.generate":
        image = capabilities()
        if (provider, row["model"]) == (image["provider"], image["model"]):
            return "explicit_paid_image", image["auth_env"]
    else:
        for p in list_providers():
            if p.id == provider and p.public()["supports_chat"]:
                if provider in LOCAL_PROVIDERS:
                    return "local_runtime", p.key_env
                if free_cloud_route(provider, row["model"]):
                    return "free_cloud_limit", p.key_env
                return "metered_chat_limit", p.key_env
    return "reference_only", ""


def _report(doc, today, provider, doctor):
    records = []
    for row in _validate(doc):
        if provider is not None and row["provider"] != provider:
            continue
        age = (today - date.fromisoformat(row["verified_at"])).days
        state = "future" if age < 0 else "expired" if age >= REVIEW_DAYS else "current"
        gate, env = _binding(row)
        record = dict(row, evidence_state=state, core_gate=gate, credential_env=env or None)
        if doctor:
            flags = []
            if state != "current":
                flags.append(state)
            if row["lifecycle"] == "deprecated":
                flags.append("deprecated")
            if gate == "reference_only":
                flags.append("no_adapter")
            elif env and not os.getenv(env, "").strip():
                flags.append("missing_credential")
            record["warnings"] = flags
        records.append(record)
    if not records:
        raise InvalidRequest("no reviewed access evidence for this provider")
    return {"schema_version": 1, "as_of": today.isoformat(), "review_days": REVIEW_DAYS,
            "network_checked": False, "entitlement_checked": False,
            "note": "Display only. Limits, billing, availability and local readiness are unverified.",
            "records": records}


def access_catalog(provider: str | None = None, *, doctor: bool = False) -> dict:
    """Inspect bundled evidence and optionally check local credential presence."""
    doc = json.loads(files("aicore").joinpath("providers.json").read_text(encoding="utf-8"))
    return _report(doc["access_evidence"], datetime.now(timezone.utc).date(), provider, doctor)
