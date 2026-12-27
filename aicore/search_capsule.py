"""A trusted host binding for a single public SearchRouter event stream."""
from dataclasses import replace
import re
import sqlite3
import time

from .budget import identifier
from .errors import BudgetExceeded, CoreError, InvalidRequest, ProviderUnavailable
from .search import SEARCH_PROVIDERS, SearchRouter
from .search_evidence import evidence_id
from .settings import Settings
from .store import DuplicateAttempt, ProviderCoolingDown, Store
from .transport import Transport

_SOURCE = "wikipedia"
_ENDPOINT = "https://en.wikipedia.org/w/api.php"
_FIXED = {"version": "preview-1", "capability": "search.wikipedia", "provider": _SOURCE,
          "privacy": "public-query", "budget": "search-request", "language": "en"}


def search_example(limit=5):
    recipe = {**_FIXED, "limit": limit}
    search_plan(recipe)
    return recipe


def search_plan(recipe):
    if (type(recipe) is not dict or recipe.keys() != _FIXED.keys() | {"limit"}
            or any(recipe[k] != v for k, v in _FIXED.items())
            or type(recipe["limit"]) is not int or not 1 <= recipe["limit"] <= 20):
        raise InvalidRequest("expected a public English Wikipedia recipe")
    spec = SEARCH_PROVIDERS.get(_SOURCE, {})
    if spec.get("auth") != "none" or spec.get("endpoint") != _ENDPOINT or spec.get("env") != "":
        raise InvalidRequest("Wikipedia profile unavailable")
    return {**_FIXED, "limit": recipe["limit"], "requests": 0, "max_requests": 1,
            "candidate": {"provider": _SOURCE, "endpoint": _ENDPOINT, "reason": "exact_source_only"},
            "verified": ["schema", "registry_endpoint", "keyless_profile"],
            "requires": ["public_query_consent", "allow_wikipedia", "daily_limit", "durable_store"],
            "availability": "unknown", "project_budget": "unchecked", "price": None,
            "unit": _FIXED["budget"], "reserve_units": 1}


class _Wikipedia(Transport):
    """Enforce a single credential-free GET even if the shared adapter changes."""
    def __init__(self):
        super().__init__(use_proxy=False)
        self.requests = 0

    def request_json(self, method, url, *, timeout):
        if method != "GET" or not url.startswith(_ENDPOINT + "?") or self.requests:
            raise InvalidRequest("unexpected Wikipedia dispatch")
        self.requests += 1
        data = super().request_json(method, url, timeout=timeout)
        rows = data.get("query", {}).get("search")
        if ("error" in data or "errors" in data or "warnings" in data or type(rows) is not list
                or any(type(r) is not dict or type(r.get("pageid")) is not int or r["pageid"] <= 0
                       or type(r.get("title")) is not str or type(r.get("snippet", "")) is not str
                       for r in rows)):
            raise ProviderUnavailable("invalid Wikipedia result")
        return data


class _Run:
    """Per-call view over existing quotas, attempts, cooldowns and optional cache."""
    def __init__(self, store, project, request_id, ttl):
        self.store = store
        self.key = "search.wikipedia:" + project + ":" + request_id
        self.cache_prefix = f"search.wikipedia:1:{ttl}:" if ttl else None
        self.cooldown = store.cooldown
        self.set_cooldown = store.set_cooldown
        self.finish = store.finish
        self.reserved = False
        self.denied = False

    def reserve(self, provider, tenant, daily, monthly, *, _check_cooldown):
        try:
            ticket = self.store.reserve(provider, tenant, daily, monthly, _attempt_id=self.key,
                                        _check_cooldown=_check_cooldown)
        except (DuplicateAttempt, ProviderCoolingDown):
            raise
        except BudgetExceeded:
            self.denied = True
            raise
        except BaseException:
            # A signal or storage error can race a successful COMMIT.
            self.reserved = None
            raise
        self.reserved = True
        return ticket

    def cache_get(self, key):
        if self.cache_prefix:
            return self.store.cache_get(self.cache_prefix + key)

    def cache_put(self, key, value, ttl):
        if self.cache_prefix:
            self.store.cache_put(self.cache_prefix + key, {**value, "query": None}, ttl)


def _valid_hit(hit):
    return (hit["provider"] == _SOURCE and hit["evidence_id"] == evidence_id(hit)
            and re.fullmatch(r"https://en\.wikipedia\.org/\?curid=[1-9][0-9]*", hit["url"])
            and hit["sources"] and all(source["provider"] == _SOURCE and source["url"] == hit["url"]
                                       for source in hit["sources"]))


def search(recipe, query, *, store, project, request_id, allow_wikipedia=False, daily_limit=0,
           cache_seconds=0, settings=None, cancel=None):
    """Pass only a public search string. The trusted host owns all keyword arguments."""
    plan = search_plan(recipe)
    identifier(project)
    identifier(request_id)
    if type(query) is not str or len(query) > 601:
        raise InvalidRequest("expected a single public search query")
    cfg = Settings.from_env() if settings is None else settings
    if (allow_wikipedia is not True or not isinstance(store, Store) or store.path == ":memory:"
            or not isinstance(cfg, Settings) or _SOURCE not in cfg.search_enabled
            or type(daily_limit) is not int or not 1 <= daily_limit <= 60
            or type(cache_seconds) is not int or not 0 <= cache_seconds <= 86400
            or type(cfg.timeout_seconds) is not int or not 1 <= cfg.timeout_seconds <= 120):
        raise InvalidRequest("bind durable state, enable Wikipedia and set a daily limit of 1..60")
    daily = cfg.search_daily_limits.get(_SOURCE)
    monthly = cfg.search_monthly_limits.get(_SOURCE)
    if (type(daily) is not int or daily < 0 or (monthly is not None and
            (type(monthly) is not int or monthly < 0)) or type(cfg.search_cache_seconds) is not int
            or cfg.search_cache_seconds < 0):
        raise InvalidRequest("invalid host search policy")
    ttl = min(cache_seconds, cfg.search_cache_seconds)
    scoped = replace(cfg, search_enabled=(_SOURCE,), search_allow_metered=False,
                     search_daily_limits={_SOURCE: min(daily, daily_limit)}, search_cache_seconds=ttl)
    raw = {"query": query, "provider": _SOURCE, "language": "en", "max_attempts": 1, "limit": plan["limit"]}
    run = _Run(store, project, request_id, ttl)
    transport = _Wikipedia()
    router = SearchRouter(scoped, run, transport)
    start = time.monotonic()
    status, output, cached, ids = "failed", None, False, []
    try:
        for event in router.events(raw, tenant=project, cancel=cancel):
            if event["kind"] == "error":
                status = {"search_cancelled": "cancelled", "search_timeout": "deadline"}.get(
                    event["code"], "budget_exceeded" if run.denied else "unavailable")
            elif event["kind"] == "result":
                result = event["result"]
                cached = result["cached"]
                hits = result["hits"]
                if not hits and result["failures"][0]["reason"] != "empty":
                    status = "upstream_error"
                    break
                if (len(hits) > plan["limit"] or result["providers"] != ([_SOURCE] if hits else [])
                        or not all(_valid_hit(hit) for hit in hits)):
                    raise ProviderUnavailable("invalid evidence")
                ids = [hit["evidence_id"] for hit in hits]
                output = {"hits": hits, "providers": result["providers"], "warnings": result["warnings"]}
                status = "completed"
    except InvalidRequest:
        status = "rejected"
    except DuplicateAttempt:
        status = "duplicate"
    except KeyboardInterrupt:
        status = "cancelled"
    except (CoreError, sqlite3.Error, OSError, KeyError, IndexError, TypeError, ValueError, RecursionError):
        status = "failed"
    attempts = int(run.reserved) if run.reserved is not None else None
    receipt = {"version": plan["version"], "capability": plan["capability"], "project": project,
               "request_id": request_id, "status": status, "cached": cached,
               "phase": "cache" if cached else "response" if output is not None else
                        "dispatch" if transport.requests else "admission",
               "route": {"provider": _SOURCE} if cached or transport.requests else None,
               "route_evidence": "cache" if cached else "response" if output is not None else
                                 "dispatch_intent" if transport.requests else None,
               "attempts": attempts, "requests": transport.requests, "evidence_ids": ids,
               "unit": plan["budget"], "reserved_units": attempts,
               "budget_state": "unknown" if attempts is None else "counted" if attempts else "not_reserved",
               "price": None, "price_evidence": "unknown", "timeout_seconds": cfg.timeout_seconds,
               "elapsed_ms": int((time.monotonic() - start) * 1000)}
    return {"receipt": receipt, "output": output}
