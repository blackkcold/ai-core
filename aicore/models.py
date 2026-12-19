"""Live model discovery: provider API is authoritative; no invented model lists.

When a vendor does not document a stable list endpoint, return an explicit
manual-configuration state. Model metadata does not imply call entitlement.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from datetime import datetime, timezone

from .errors import InvalidRequest, ProviderUnavailable, UpstreamError
from .registry import get_provider
from .agy import AgyCLIAdapter, MAX_MODEL_LENGTH, MODEL_PATTERN as AGY_MODEL_PATTERN
from .store import Store
from .transport import Transport

_CATALOG_LOCKS = tuple(threading.Lock() for _ in range(64))
_EFFORT_LEVELS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
_AGY_EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
_AGY_UNSUFFIXED_EFFORTS = {
    "gemini-4-neon": ("low", "medium", "high", "xhigh"),
    "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
    "gemini-4-carbon": ("low", "medium", "high"),
    "gemini-4-argon": ("low", "medium", "high"),
    "gemini-3.8-flash": ("low", "medium", "high"),
    "gemini-3.7-flash": ("low", "medium", "high"),
    "gemini-3.6-flash": ("low", "medium", "high"),
    "gemini-3.1-pro": ("high",),
}
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_AGY_MODEL_LINE = re.compile(
    r"^\s*(gemini-[A-Za-z0-9][A-Za-z0-9._+-]{0,178})[ \t]{2,}(.+?)\s*$"
)


def _agy_models(stdout: str, pricing_url: str) -> list[dict]:
    """Parse only documented Gemini slug/display-name rows from `agy models`.

    The official CLI currently documents a plain-text list. Unknown output is
    intentionally ignored so a CLI format change falls back to manual entry.
    """
    parsed = []
    seen = set()
    for line in _ANSI_ESCAPE.sub("", stdout).splitlines()[:5000]:
        match = _AGY_MODEL_LINE.match(line)
        if not match:
            continue
        ident, name = match.groups()
        lowered_name = name.casefold()
        if (len(ident) > MAX_MODEL_LENGTH or not AGY_MODEL_PATTERN.fullmatch(ident) or
                ident in seen or "orchestrator" in ident.casefold() or
                "orchestrator" in lowered_name):
            continue
        seen.add(ident)
        parsed.append({"id": ident, "name": name.strip()})

    family_levels: dict[str, set[str]] = {}
    for row in parsed:
        family, separator, suffix = row["id"].rpartition("-")
        if separator and suffix in _AGY_EFFORT_ORDER:
            family_levels.setdefault(family, set()).add(suffix)

    result = []
    for row in parsed:
        ident = row["id"]
        family, separator, suffix = ident.rpartition("-")
        levels = family_levels.get(family, set()) if separator else set()
        source = "official_cli_model_catalog"
        if ident in _AGY_UNSUFFIXED_EFFORTS:
            levels = set(_AGY_UNSUFFIXED_EFFORTS[ident])
            source = "official_model_docs"
        capabilities = {}
        if levels and (suffix in _AGY_EFFORT_ORDER or ident in _AGY_UNSUFFIXED_EFFORTS):
            capabilities["reasoning_effort"] = {
                "supported_levels": [level for level in _AGY_EFFORT_ORDER if level in levels],
                "parameter": "--effort", "verified": True, "source": source,
            }
        result.append({"id": row["id"], "name": row["name"],
                       "capabilities": capabilities,
                       "capabilities_verified": bool(capabilities),
                       "pricing_url": pricing_url})
    return result


def _catalog_lock(key: str) -> threading.Lock:
    return _CATALOG_LOCKS[hash(key) % len(_CATALOG_LOCKS)]


def _cache_keys(provider_id: str, tenant: str, key: str, region: str | None) -> tuple[str, str]:
    fingerprint = hashlib.sha256((tenant + ":" + provider_id + ":" +
                                  (region or "") + ":" + key).encode("utf-8")).hexdigest()
    root = "models:" + fingerprint
    return root + ":fresh", root + ":stale"


def _reasoning_levels(item: dict, provider_id: str = "", model_id: str = "") -> list[str]:
    candidates = []
    effort = item.get("effort")
    if isinstance(effort, dict):
        candidates.append(effort.get("supported_levels"))
    elif isinstance(effort, list):
        candidates.append(effort)
    for source in (item.get("capabilities"), item.get("features"), item.get("reasoning")):
        if not isinstance(source, dict):
            continue
        reasoning = source.get("reasoning")
        if isinstance(reasoning, dict):
            candidates.extend((reasoning.get("effort"), reasoning.get("supported_levels")))
        effort_value = source.get("reasoning_effort")
        if isinstance(effort_value, dict):
            candidates.append(effort_value.get("supported_levels"))
        elif isinstance(effort_value, list):
            candidates.append(effort_value)
    reasoning_effort = item.get("reasoning_effort")
    if isinstance(reasoning_effort, dict):
        candidates.append(reasoning_effort.get("supported_levels"))
    elif isinstance(reasoning_effort, list):
        candidates.append(reasoning_effort)
    candidates.append(item.get("supported_reasoning_levels"))
    # Ollama exposes model-defined `think` values from /api/show, not /api/tags.
    thinking = item.get("thinking")
    thinking_values = thinking.get("values") if isinstance(thinking, dict) else None
    if isinstance(thinking_values, list):
        named = [value for value in thinking_values
                 if isinstance(value, str) and value in _EFFORT_LEVELS]
        if named:
            return (["none"] if False in thinking_values else []) + named
        if False in thinking_values and True in thinking_values:
            return ["none"]
    for values in candidates:
        if isinstance(values, list):
            levels = [value for value in values if isinstance(value, str) and value in _EFFORT_LEVELS]
            if levels:
                # DeepSeek explicitly accepts `none` to disable thinking, while
                # other providers must advertise that level themselves.
                if provider_id == "deepseek" and "none" not in levels:
                    return ["none", *levels]
                return levels
    return []


def _is_ollama_cloud_model(item: dict, ident: str) -> bool:
    remote_model = item.get("remote_model", item.get("remoteModel"))
    remote_host = item.get("remote_host", item.get("remoteHost"))
    lowered = ident.lower()
    return bool(remote_model or remote_host) or lowered.endswith((":cloud", "-cloud"))


def credential_headers(provider, key: str) -> dict:
    if provider.auth == "none":
        return {}
    if not key:
        return {}
    if provider.auth == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if provider.auth == "google":
        return {"x-goog-api-key": key}
    return {"Authorization": "Bearer " + key}


def _normalized(provider, payload: dict) -> list[dict]:
    if provider.protocol == "ollama":
        rows = payload.get("models") or []
    elif provider.protocol == "gemini":
        rows = payload.get("models") or []
    else:
        rows = payload.get("data") or []
    if not isinstance(rows, list):
        raise ProviderUnavailable("invalid model catalog response")
    out = []
    seen = set()
    for item in rows[:5000]:
        if not isinstance(item, dict):
            continue
        ident = item.get("id") or item.get("name") or item.get("model")
        if not isinstance(ident, str):
            continue
        if provider.protocol == "gemini" and ident.startswith("models/"):
            ident = ident.removeprefix("models/")
        endpoints = item.get("supported_endpoints")
        command_endpoints = None
        if provider.id == "command-code" and isinstance(endpoints, list):
            command_endpoints = [
                route for route in endpoints
                if isinstance(route, str) and route.lstrip("/") in {
                    "chat/completions", "v1/chat/completions", "provider/v1/chat/completions",
                }
            ]
            if not command_endpoints:
                continue
        if not ident or ident in seen:
            continue
        seen.add(ident)
        capabilities = {}
        if command_endpoints:
            capabilities["supported_endpoints"] = ["/v1/chat/completions"]
        if provider.id == "ollama-local" and _is_ollama_cloud_model(item, ident):
            capabilities["metered_proxy"] = True
        if isinstance(item.get("supportedGenerationMethods"), list):
            capabilities["generation_methods"] = item["supportedGenerationMethods"]
        if isinstance(item.get("inputModalities"), list):
            capabilities["input_modalities"] = item["inputModalities"]
        if isinstance(item.get("outputModalities"), list):
            capabilities["output_modalities"] = item["outputModalities"]
        for field in ("inputTokenLimit", "outputTokenLimit", "context_window"):
            if isinstance(item.get(field), int) and item[field] >= 0:
                capabilities[field] = item[field]
        limits = item.get("token_limits") or item.get("limit")
        if isinstance(limits, dict):
            for source, target in (("context_window", "context_window"),
                                   ("context", "context_window"),
                                   ("max_output_token_length", "outputTokenLimit"),
                                   ("output", "outputTokenLimit")):
                value = limits.get(source)
                if isinstance(value, int) and value >= 0:
                    capabilities[target] = value
        if isinstance(item.get("capabilities"), list):
            capabilities["features"] = [x for x in item["capabilities"] if isinstance(x, str)]
        elif isinstance(item.get("capabilities"), dict):
            safe = {}
            for name in ("reasoning", "tools", "modalities", "vision", "structured_outputs"):
                value = item["capabilities"].get(name)
                if isinstance(value, (dict, list, bool, str, int)):
                    safe[name] = value
            if safe:
                capabilities.update(safe)
        if isinstance(item.get("features"), dict):
            for name in ("reasoning", "thinking", "tools", "modalities"):
                value = item["features"].get(name)
                if isinstance(value, (dict, list, bool, str, int)):
                    capabilities.setdefault(name, value)
        levels = (_reasoning_levels(item, provider.id, ident)
                  if provider.protocol in {"openai", "ollama"} else [])
        if levels:
            capabilities["reasoning_effort"] = {
                "supported_levels": levels,
                "parameter": "think" if provider.protocol == "ollama" else "reasoning_effort",
                "verified": True,
            }
        out.append({"id": ident, "name": item.get("displayName") or ident,
                    "capabilities": capabilities, "capabilities_verified": bool(capabilities),
                    "pricing_url": provider.pricing})
        if len(out) >= 2000:
            break
    return out


class ModelCatalog:
    def __init__(self, store: Store, transport: Transport | None = None, *, timeout=20):
        self.store, self.transport, self.timeout = store, transport or Transport(), timeout

    def _list_agy(self, provider, *, refresh: bool, tenant: str, region: str | None) -> dict:
        """Discover models only when this catalog is explicitly requested."""
        if region == "global":
            region = None
        elif region is not None and region not in provider.regions:
            raise InvalidRequest("unsupported region: " + region)
        fresh_key, stale_key = _cache_keys(provider.id, tenant, "", region)
        error_key = fresh_key + ":backoff"
        starting = self.store.cache_get(fresh_key)
        if not refresh and starting:
            return {**starting, "source": "cached_provider_cli"}

        with _catalog_lock(fresh_key):
            saved = self.store.cache_get(fresh_key)
            if not refresh and saved:
                return {**saved, "source": "cached_provider_cli"}
            if refresh and saved and saved.get("fetched_at") != (starting or {}).get("fetched_at"):
                return {**saved, "source": "cached_provider_cli"}
            stale = self.store.cache_get(stale_key)
            if self.store.cache_get(error_key):
                if stale:
                    return {**stale, "source": "stale_provider_cli",
                            "message": "Model-list refresh is paused after a CLI failure."}
                raise ProviderUnavailable("Antigravity CLI model discovery is temporarily paused")

            cli = AgyCLIAdapter(timeout=min(self.timeout, 20))
            try:
                output = cli.list_models_output()
            except (ProviderUnavailable, OSError, ValueError):
                output = None
            if output is not None:
                models = _agy_models(output, provider.pricing)
                if models:
                    result = {"provider": provider.id, "models": models,
                              "source": "provider_cli",
                              "fetched_at": datetime.now(timezone.utc).isoformat(),
                              "pricing_url": provider.pricing,
                              "note": "Listed Gemini slugs are account-visible CLI choices, not a free-tier or billing guarantee."}
                    self.store.cache_put(fresh_key, result, 3600)
                    self.store.cache_put(stale_key, result, 86400)
                    return result

            if stale:
                self.store.cache_put(error_key, {"failed_at": datetime.now(timezone.utc).isoformat()}, 5)
                return {**stale, "source": "stale_provider_cli",
                        "message": "CLI model discovery failed; showing the last cached catalog."}
            result = {"provider": provider.id, "models": [], "source": "manual_required",
                      "message": "Install and sign in to the official Antigravity CLI or enter an exact Gemini model slug. If the CLI output format is unrecognized, update it and retry.",
                      "pricing_url": provider.pricing}
            self.store.cache_put(fresh_key, result, 30)
            return result

    def list(self, provider_id: str, *, refresh: bool = False, tenant: str = "local",
             region: str | None = None) -> dict:
        if provider_id == "auto":
            from .free import local_status
            statuses = local_status(self.transport, timeout=min(self.timeout, 4), store=self.store,
                                    refresh=refresh, tenant=tenant)
            return {"provider": "auto", "source": "local_discovery",
                    "models": [{**row, "provider": s["provider"]}
                               for s in statuses for row in s["models"]],
                    "note": "Only installed local models are listed; hosted free tiers need keys."}
        provider = get_provider(provider_id)
        if provider.protocol == "agy-cli":
            return self._list_agy(provider, refresh=refresh, tenant=tenant, region=region)
        key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
        models_url = provider.model_endpoint(region)
        if not models_url:
            if provider.protocol == "copilot-cli":
                return {"provider": provider.id, "models": [], "source": "manual_required",
                        "message": "Use the official copilot CLI model picker and enter an exact model ID.",
                        "pricing_url": provider.pricing}
            return {"provider": provider.id, "models": [], "source": "manual_required",
                    "message": "No verified model listing endpoint; configure an exact model ID.",
                    "pricing_url": provider.pricing}
        if not key and provider.auth != "none" and provider.id != "openrouter" and not provider.keyless_model_discovery:
            return {"provider": provider.id, "models": [], "source": "credentials_required",
                    "key_env": provider.key_env, "pricing_url": provider.pricing}
        fresh_key, stale_key = _cache_keys(provider.id, tenant, key, region)
        error_key = fresh_key + ":backoff"
        starting = self.store.cache_get(fresh_key)
        if not refresh and starting:
            return {**starting, "source": "cached_provider_api"}
        with _catalog_lock(fresh_key):
            saved = self.store.cache_get(fresh_key)
            if not refresh and saved:
                return {**saved, "source": "cached_provider_api"}
            if refresh and saved and saved.get("fetched_at") != (starting or {}).get("fetched_at"):
                return {**saved, "source": "cached_provider_api"}
            stale = self.store.cache_get(stale_key)
            recent_error = self.store.cache_get(error_key)
            if recent_error:
                if stale:
                    return {**stale, "source": "stale_provider_api",
                            "message": "Model-list refresh is temporarily paused after an upstream failure."}
                raise ProviderUnavailable("model-list refresh is temporarily paused after an upstream failure")
            try:
                payload = self.transport.request_json(
                    "GET", models_url, headers=credential_headers(provider, key), timeout=self.timeout)
                models = _normalized(provider, payload)
            except (InvalidRequest, ProviderUnavailable, UpstreamError, OSError, ValueError) as exc:
                retry_seconds = 8 if isinstance(exc, UpstreamError) and exc.status_code == 429 else 3
                if isinstance(exc, UpstreamError) and exc.retry_after:
                    retry_seconds = min(30, max(5, exc.retry_after))
                self.store.cache_put(error_key, {"failed_at": datetime.now(timezone.utc).isoformat()}, retry_seconds)
                if stale:
                    return {**stale, "source": "stale_provider_api",
                            "message": "Model-list refresh failed; showing the last cached catalog."}
                raise
            result = {"provider": provider.id, "models": models, "source": "provider_api",
                      "fetched_at": datetime.now(timezone.utc).isoformat(),
                      "pricing_url": provider.pricing,
                      "note": "Listed models are not necessarily enabled on this account; prices may differ by plan."}
            local_catalog = provider.id in {"ollama-local", "lm-studio-local"}
            fresh_ttl = (3600 if models else 10) if local_catalog else 3600
            self.store.cache_put(fresh_key, result, fresh_ttl)
            if not local_catalog:
                self.store.cache_put(stale_key, result, 86400)
            return result

    def cached_model(self, provider_id: str, model_id: str, *, tenant: str = "local",
                     region: str | None = None) -> dict | None:
        provider = get_provider(provider_id)
        if provider.protocol == "agy-cli" and region == "global":
            region = None
        key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
        fresh_key, stale_key = _cache_keys(provider.id, tenant, key, region)
        cached = self.store.cache_get(fresh_key) or self.store.cache_get(stale_key)
        if not cached:
            return None
        return next((item for item in cached.get("models", []) if item.get("id") == model_id), None)

    def model_capabilities(self, provider_id: str, model_id: str, *, tenant: str = "local",
                           region: str | None = None, discover: bool = True) -> dict | None:
        """Return cached model capabilities, discovering local Ollama controls on demand.

        `/api/tags` does not include thinking levels. Avoid probing each model during a
        catalog refresh or chat with automatic effort; request `/api/show` only when a
        caller opens the selected model's capabilities or explicitly chooses an effort.
        """
        provider = get_provider(provider_id)
        base = self.cached_model(provider_id, model_id, tenant=tenant, region=region)
        if provider.id == "deepseek" and model_id in {"deepseek-flash", "deepseek-v4-pro"}:
            detail = {"supported_levels": ["none", "low", "high", "max"],
                      "parameter": "reasoning_effort", "verified": True,
                      "source": "documented_deepseek_model_family"}
            base = dict(base or {"id": model_id, "name": model_id,
                                 "capabilities": {}, "capabilities_verified": True})
            base["capabilities"] = {**(base.get("capabilities") or {}),
                                    "reasoning_effort": detail}
            base["capabilities_verified"] = True
            return base
        if not discover or provider.id != "ollama-local":
            return base
        if not base:
            catalog = self.list(provider_id, tenant=tenant, region=region)
            base = next((item for item in catalog.get("models", []) if item.get("id") == model_id), None)
        if not base:
            return None

        key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
        fingerprint = hashlib.sha256((tenant + ":" + provider.id + ":" +
                                      (region or "") + ":" + key + ":" + model_id).encode("utf-8")).hexdigest()
        detail_key = "model-detail:" + fingerprint + ":fresh"
        error_key = "model-detail:" + fingerprint + ":backoff"
        saved = self.store.cache_get(detail_key)
        if saved:
            merged = dict(base)
            merged["capabilities"] = {**(base.get("capabilities") or {}),
                                      **(saved.get("capabilities") or {})}
            merged["capabilities_verified"] = bool(merged["capabilities"])
            return merged

        with _catalog_lock(detail_key):
            saved = self.store.cache_get(detail_key)
            if saved:
                merged = dict(base)
                merged["capabilities"] = {**(base.get("capabilities") or {}),
                                          **(saved.get("capabilities") or {})}
                merged["capabilities_verified"] = bool(merged["capabilities"])
                return merged
            if self.store.cache_get(error_key):
                return base
            try:
                payload = self.transport.request_json(
                    "POST", provider.endpoint(region).rstrip("/") + "/api/show",
                    headers=credential_headers(provider, key),
                    body={"model": model_id}, timeout=self.timeout)
                if not isinstance(payload, dict):
                    raise ProviderUnavailable("invalid Ollama model detail response")
                levels = _reasoning_levels(payload, provider.id, model_id)
                capabilities = {}
                thinking = payload.get("thinking")
                if isinstance(thinking, dict):
                    values = thinking.get("values")
                    if isinstance(values, list):
                        safe_values = [value for value in values if isinstance(value, (bool, str))]
                        capabilities["thinking_controls"] = {
                            "values": safe_values,
                            "default": thinking.get("default")
                            if isinstance(thinking.get("default"), (bool, str, type(None))) else None,
                        }
                if levels:
                    capabilities["reasoning_effort"] = {
                        "supported_levels": levels,
                        "parameter": "think",
                        "verified": True,
                        "source": "ollama_api_show",
                    }
                result = {"capabilities": capabilities}
                self.store.cache_put(detail_key, result, 3600)
                merged = dict(base)
                merged["capabilities"] = {**(base.get("capabilities") or {}), **capabilities}
                merged["capabilities_verified"] = bool(merged["capabilities"])
                return merged
            except (InvalidRequest, ProviderUnavailable, UpstreamError, OSError, ValueError):
                self.store.cache_put(error_key, {"failed_at": datetime.now(timezone.utc).isoformat()}, 3)
                return base
