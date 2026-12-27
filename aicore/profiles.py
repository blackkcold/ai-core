"""Trusted operator files for single-turn chat. Never part of wire requests."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

from .errors import BudgetExceeded, InvalidRequest, MissingCredential, ProviderUnavailable
from .free import LOCAL_PROVIDERS, free_cloud_route, local_is_unmetered
from .llm import ChatGateway, MODEL_PATTERN, validate_chat
from .registry import Provider, get_provider, list_providers
from .settings import Settings
from .store import Store
from .transport import Transport

_FIELDS = {"version", "id", "provider", "model", "region", "enabled", "free_only", "daily_limit"}
_ROUTES = (*LOCAL_PROVIDERS, "openai", "deepseek", "openrouter")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidRequest("duplicate profile field")
        result[key] = value
    return result


def _load_document(path: str | Path) -> dict:
    """Read exactly one bounded, local operator file. No URL or include mechanism."""
    if str(path).replace("\\", "/").startswith("//") or "://" in str(path):
        raise InvalidRequest("expected a local profile file")
    try:
        file = Path(path)
        if not file.is_file():
            raise InvalidRequest("expected a regular profile file")
        with file.open("rb") as source:
            data = source.read(16385)
        if len(data) > 16384:
            raise InvalidRequest("profile exceeds 16 KiB")
        raw = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        raise InvalidRequest("cannot read UTF-8 profile JSON") from None
    return raw


def load_profile(path: str | Path) -> dict:
    raw = _load_document(path)
    _resolve(raw)
    return raw


@dataclass(frozen=True)
class _Profile:
    id: str
    provider: Provider
    model: str
    region: str
    enabled: bool
    free_only: bool
    daily_limit: int
    route: str

    @property
    def bucket(self):
        return "profile:" + self.id

    def describe(self):
        p = self.provider
        return {"version": 1, "id": self.id, "provider": p.id, "model": self.model,
                "region": self.region, "enabled": self.enabled, "free_only": self.free_only,
                "daily_limit": self.daily_limit, "route": self.route, "protocol": p.protocol,
                "endpoint": p.endpoint(self.region), "auth_env": p.key_env or None,
                "capabilities": ["chat"], "docs": p.docs, "pricing": p.pricing}


def _resolve(raw: dict) -> _Profile:
    if not isinstance(raw, dict) or set(raw) != _FIELDS:
        raise InvalidRequest("profile fields must be exactly " + ", ".join(sorted(_FIELDS)))
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise InvalidRequest("unsupported profile version")
    ident = raw["id"]
    if (not isinstance(ident, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", ident)
            or ident == "auto" or any(p.id == ident for p in list_providers())):
        raise InvalidRequest("invalid or reserved profile id")
    if raw["provider"] not in _ROUTES:
        raise InvalidRequest("unsupported profile provider")
    provider = get_provider(raw["provider"])
    if raw["region"] not in provider.regions:
        raise InvalidRequest("unsupported provider region")
    model = raw["model"]
    if not isinstance(model, str) or model.lower() == "auto" or not MODEL_PATTERN.fullmatch(model):
        raise InvalidRequest("an exact model ID is required")
    if any(type(raw[k]) is not bool for k in ("enabled", "free_only")):
        raise InvalidRequest("enabled and free_only must be boolean")
    limit = raw["daily_limit"]
    if type(limit) is not int or not 0 <= limit <= 10000:
        raise InvalidRequest("daily_limit must be an integer from 0 to 10000")
    if provider.id in LOCAL_PROVIDERS:
        if not local_is_unmetered(provider.id, model) or model.lower().endswith((":cloud", "-cloud")):
            raise InvalidRequest("cloud proxy models are not local profiles")
        route = "local"
    elif free_cloud_route(provider.id, model):
        route = "free_cloud"
    else:
        if raw["free_only"]:
            raise InvalidRequest("free_only forbids this route")
        route = "metered"
    return _Profile(ident, provider, model, raw["region"], raw["enabled"],
                    raw["free_only"], limit, route)


def validate(raw: dict) -> dict:
    """Return only registry-derived public connection details and validated fields."""
    return _resolve(raw).describe()


def _status(profile: _Profile, settings: Settings, store: Store) -> dict:
    problems = []
    if not profile.enabled:
        problems.append("disabled")
    key = profile.provider.key_env
    if key and not os.getenv(key, "").strip():
        problems.append("missing_credential")
    limits = [(profile.bucket, profile.daily_limit)]
    if profile.route == "metered":
        limits.append(("llm:global", settings.llm_daily_limit))
    elif profile.route == "free_cloud":
        limits.append(("llm:free", settings.free_cloud_daily_limit))
    remaining = {name: max(0, limit - store.quota_snapshot(name)["used_today"])
                 for name, limit in limits}
    if not all(remaining.values()):
        problems.append("budget_exhausted")
    return {**profile.describe(), "ready": not problems, "problems": problems,
            "remaining_today": remaining, "network_checked": False}


def doctor(raw: dict, settings: Settings, store: Store) -> dict:
    """Offline readiness only. Never test credentials or submit a prompt."""
    return _status(_resolve(raw), settings, store)


def chat(raw: dict, prompt: str, settings: Settings, store: Store, *,
         transport: Transport | None = None) -> dict:
    """Operator-only dispatch. The application supplies just the prompt."""
    profile = _resolve(raw)
    if not isinstance(prompt, str) or not prompt.strip():
        raise InvalidRequest("a nonempty text prompt is required")
    request = validate_chat({"provider": profile.provider.id, "model": profile.model,
                             "region": profile.region,
                             "messages": [{"role": "user", "content": prompt}]})
    problems = _status(profile, settings, store)["problems"]
    if "disabled" in problems:
        raise InvalidRequest("profile is disabled")
    if "missing_credential" in problems:
        raise MissingCredential("missing provider credential")
    if "budget_exhausted" in problems:
        raise BudgetExceeded("profile or shared daily limit reached")
    local = profile.route == "local"
    gateway = ChatGateway(store, transport or Transport(use_proxy=not local),
                          timeout=max(settings.timeout_seconds, 60),
                          daily_limit=settings.llm_daily_limit,
                          capture_openrouter_usage=settings.capture_openrouter_usage,
                          free_cloud_daily_limit=settings.free_cloud_daily_limit)
    # Profile attempts include failed local discovery. ChatGateway independently
    # reserves the existing global budget immediately before hosted dispatch.
    ticket = store.reserve(profile.bucket, "local", profile.daily_limit)
    status = "failed"
    try:
        try:
            result = gateway.chat(request, exact_local=local)
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise ProviderUnavailable("profile upstream request failed") from None
        status = "success"
        return result
    finally:
        store.finish(ticket, status)
