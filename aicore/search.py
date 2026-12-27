"""Portable search policy, accounting and execution shared by all front ends."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .errors import (BudgetExceeded, CoreError, InvalidRequest, ProviderUnavailable,
                     SearchCancelled, SearchTimeout, UpstreamError)
from .search_evidence import merge_hits
from .search_providers import (DEFAULT_ORDER, RECENCY_DAYS, SEARCH_PROVIDERS,
                               _call, _filter_recency, _hits, list_search_providers)
from .settings import Settings
from .store import ProviderCoolingDown, Store
from .transport import Transport


@dataclass(frozen=True)
class SearchQuery:
    query: str
    limit: int = 6
    recency: str | None = None
    language: str | None = None
    provider: str | None = None
    mode: str = "free-first"
    max_attempts: int = 3
    category: str = "general"

    @classmethod
    def parse(cls, data: dict):
        if not isinstance(data, dict):
            raise InvalidRequest("search request must be an object")
        query = data.get("query", "")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 600:
            raise InvalidRequest("query must contain 1..600 characters")
        for field in ("recency", "provider", "mode", "category"):
            if data.get(field) is not None and not isinstance(data[field], str):
                raise InvalidRequest("invalid " + field)
        if re.search(r"[\ud800-\udfff]", query):
            raise InvalidRequest("invalid query encoding")
        limit = data.get("limit", 6)
        attempts = data.get("max_attempts", 3)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise InvalidRequest("limit must be 1..20")
        if type(attempts) is not int or not 1 <= attempts <= 6:
            raise InvalidRequest("max_attempts must be 1..6")
        recency = data.get("recency")
        if recency is not None and recency not in RECENCY_DAYS:
            raise InvalidRequest("recency must be 24h,7d,30d,90d,1y or null")
        language = data.get("language")
        if language is not None and (not isinstance(language, str) or
                                     not re.fullmatch(r"[a-zA-Z]{2}(-[a-zA-Z]{2})?", language)):
            raise InvalidRequest("language must be a language code")
        provider = data.get("provider")
        if provider is not None and provider not in SEARCH_PROVIDERS:
            raise InvalidRequest("unknown search provider")
        mode = data.get("mode", "free-first")
        if mode not in {"free-first", "deep"}:
            raise InvalidRequest("mode must be free-first or deep")
        category = data.get("category", "general")
        if category not in {"general", "research", "news", "developer", "books"}:
            raise InvalidRequest("invalid search category")
        return cls(query.strip(), limit, recency, language, provider, mode, attempts, category)


@dataclass
class _PendingSearch:
    event: threading.Event
    result: dict | None = None
    error: BaseException | None = None


@dataclass(frozen=True)
class _Control:
    cancel: threading.Event | None = None
    deadline: float | None = None

    def check(self, timeout: float) -> float:
        if self.cancel is not None and self.cancel.is_set():
            raise SearchCancelled("search cancelled")
        if self.deadline is None:
            return timeout
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise SearchTimeout("search deadline exceeded")
        return min(timeout, remaining)


class SearchRouter:
    def __init__(self, settings: Settings, store: Store, transport: Transport | None = None,
                 *, max_concurrency: int = 4):
        if type(max_concurrency) is not int or not 1 <= max_concurrency <= 8:
            raise ValueError("max_concurrency must be 1..8")
        self.settings, self.store = settings, store
        self.transport = transport or Transport()
        self._provider_slots = threading.BoundedSemaphore(max_concurrency)
        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, _PendingSearch] = {}

    def _plan(self, raw: dict, tenant: str):
        q = SearchQuery.parse(raw)
        if not isinstance(tenant, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", tenant):
            raise InvalidRequest("invalid tenant")
        enabled = [p for p in DEFAULT_ORDER if p in self.settings.search_enabled]
        if q.provider:
            if q.provider not in enabled:
                raise InvalidRequest("provider is disabled")
            enabled = [q.provider]
        else:
            enabled = [p for p in enabled if q.category in
                       SEARCH_PROVIDERS[p].get("categories", ["general"])]
        key_data = {"retrieval_version": 1, "tenant": tenant, "query": q.query, "limit": q.limit, "recency": q.recency,
                    "lang": q.language, "category": q.category, "providers": enabled, "mode": q.mode,
                    "max_attempts": q.max_attempts, "metered": self.settings.search_allow_metered}
        cache_key = hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()
        return q, enabled, cache_key

    def search(self, raw: dict, tenant: str = "local") -> dict:
        q, enabled, cache_key = self._plan(raw, tenant)
        cached = self.store.cache_get(cache_key)
        if cached:
            return {**cached, "cached": True, "attempts": 0}
        with self._inflight_lock:
            pending = self._inflight.get(cache_key)
            leader = pending is None
            if leader:
                pending = _PendingSearch(threading.Event())
                self._inflight[cache_key] = pending
        if not leader:
            pending.event.wait()
            if pending.error is not None:
                raise pending.error
            if pending.result is None:
                raise ProviderUnavailable("shared search did not produce a result")
            return {**pending.result, "cached": True, "attempts": 0}
        try:
            # A preceding leader may have populated the persistent cache between
            # our initial lookup and registration in the in-flight map.
            cached = self.store.cache_get(cache_key)
            if cached:
                result = {**cached, "cached": True, "attempts": 0}
            else:
                events = self._retrieve(q, tenant, enabled, cache_key, _Control())
                result = next(event["result"] for event in events if event["kind"] == "result")
            pending.result = result
            return result
        except BaseException as exc:
            pending.error = exc
            raise
        finally:
            with self._inflight_lock:
                if self._inflight.get(cache_key) is pending:
                    del self._inflight[cache_key]
            pending.event.set()

    def events(self, raw: dict, tenant: str = "local", *,
               cancel: threading.Event | None = None) -> Iterator[dict]:
        """An independently cancellable run. Validation precedes the first event."""
        q, enabled, cache_key = self._plan(raw, tenant)
        control = _Control(cancel, time.monotonic() + self.settings.timeout_seconds)
        yield {"version": 1, "seq": 0, "kind": "started"}
        seq = 1
        try:
            control.check(1)
            cached = self.store.cache_get(cache_key)
            control.check(1)
            if cached:
                yield {"version": 1, "seq": seq, "kind": "result",
                       "result": {**cached, "cached": True, "attempts": 0}}
                return
            for event in self._retrieve(q, tenant, enabled, cache_key, control):
                yield {"version": 1, "seq": seq, **event}
                seq += 1
        except CoreError as exc:
            yield {"version": 1, "seq": seq, "kind": "error", "code": exc.code}

    @contextmanager
    def _slot(self, control):
        while not self._provider_slots.acquire(timeout=control.check(0.1)):
            pass
        try:
            control.check(1)
            yield
        finally:
            self._provider_slots.release()

    def _retrieve(self, q: SearchQuery, tenant: str, enabled: list[str],
                  cache_key: str, control: _Control) -> Iterator[dict]:
        attempted, failures, all_hits, used, warnings = 0, [], [], [], []
        for provider in enabled:
            control.check(1)
            if attempted >= q.max_attempts:
                break
            spec = SEARCH_PROVIDERS[provider]
            if q.recency and spec.get("supports_recency") is False:
                failures.append({"provider": provider, "reason": "unsupported_recency"})
                continue
            key = os.getenv(spec["env"], "").strip() if spec["env"] else ""
            if not self.settings.search_allow_metered:
                if spec["auth"] == "required":
                    failures.append({"provider": provider, "reason": "metered_disabled"})
                    continue
                key = ""  # opt into metered mode even if a key is present
            if spec["auth"] == "required" and not key:
                failures.append({"provider": provider, "reason": "missing_key"})
                continue
            if self.store.cooldown(provider):
                failures.append({"provider": provider, "reason": "cooldown"})
                continue
            if provider not in self.settings.search_daily_limits:
                failures.append({"provider": provider, "reason": "missing_budget"})
                continue
            hits = []
            try:
                with self._slot(control):
                    attempt = self.store.reserve(
                        provider, tenant, self.settings.search_daily_limits[provider],
                        self.settings.search_monthly_limits.get(provider), _check_cooldown=True)
                    attempted += 1
                    try:
                        timeout = control.check(self.settings.timeout_seconds)
                        hits = _call(provider, q, key, self.transport, timeout)
                        control.check(1)
                    except UpstreamError as exc:
                        # Publish before releasing this slot. Already dispatched
                        # calls may finish out of order on other connections.
                        if exc.status_code >= 400:
                            fallback = {402: 86400, 429: 60}.get(exc.status_code, 30)
                            if exc.retry_after:
                                self.store.set_cooldown(provider, exc.retry_after, until=exc.retry_at)
                            else:
                                self.store.set_cooldown(provider, fallback)
                        raise
                    except (SearchTimeout, SearchCancelled) as exc:
                        self.store.finish(attempt, exc.code)
                        raise
                    except (AttributeError, TypeError, ValueError, OSError, KeyError, IndexError):
                        raise ProviderUnavailable("invalid search response") from None
                self.store.finish(attempt, "success")
                if q.recency in {"90d"} and provider in {"firecrawl", "brave"}:
                    warnings.append(provider + ": no equivalent upstream 90-day filter; locally filtered dated results")
                hits = _filter_recency(hits, q.recency)
                if hits:
                    used.append(provider)
                    all_hits.extend(hits)
                else:
                    failures.append({"provider": provider, "reason": "empty"})
            except UpstreamError as exc:
                self.store.finish(attempt, "http_" + str(exc.status_code))
                failures.append({"provider": provider, "reason": "http_" + str(exc.status_code)})
            except ProviderCoolingDown:
                failures.append({"provider": provider, "reason": "cooldown"})
                continue
            except ProviderUnavailable as exc:
                self.store.finish(attempt, "error")
                failures.append({"provider": provider, "reason": exc.code})
                self.store.set_cooldown(provider, 30)
            except InvalidRequest as exc:
                self.store.finish(attempt, "error")
                failures.append({"provider": provider, "reason": exc.code})
            except BudgetExceeded:
                failures.append({"provider": provider, "reason": "local_budget_exceeded"})
                continue
            control.check(1)
            success = bool(hits)
            yield {"kind": "provider", "provider": provider,
                   "status": "success" if success else failures[-1]["reason"]}
            if success and q.mode == "free-first":
                break
        control.check(1)
        unique = merge_hits(all_hits, q.limit)
        out = {"query": q.query, "hits": unique, "providers": used,
               "attempts": attempted, "cached": False, "failures": failures, "warnings": warnings,
               "date_filter_note": "Undated results may not satisfy the requested recency" if q.recency else None}
        control.check(1)
        if unique:
            self.store.cache_put(cache_key, out, self.settings.search_cache_seconds)
        if attempted == 0:
            raise ProviderUnavailable("no search provider is eligible; check configuration, keys and budgets")
        control.check(1)
        yield {"kind": "result", "result": out}
