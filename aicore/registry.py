"""Versioned registry for known, documented provider endpoints.

Server callers choose provider IDs, not arbitrary URLs. This is intentional:
untrusted base_url fields would turn the gateway into an SSRF proxy.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from urllib.parse import urlsplit


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base_url: str | None
    models_url: str | None
    protocol: str
    auth: str
    key_env: str
    docs: str
    pricing: str
    regions: tuple[str, ...] = ()
    regional_base_urls: dict[str, str] = field(default_factory=dict)
    keyless_model_discovery: bool = False
    supports_streaming_override: bool | None = None
    group: str = "cloud"
    note: str = ""

    def endpoint(self, region: str | None = None) -> str:
        if self.base_url is None:
            raise RegistryError("provider does not use an HTTP endpoint")
        if region:
            if region not in self.regions:
                raise RegistryError("unsupported region: " + region)
            return self.regional_base_urls.get(region, self.base_url)
        return self.base_url

    def model_endpoint(self, region: str | None = None) -> str | None:
        if self.models_url is None:
            return None
        if region is None or self.base_url is None:
            return self.models_url
        endpoint = self.endpoint(region)
        base = urlsplit(self.base_url)
        listing = urlsplit(self.models_url)
        suffix = listing.path[len(base.path):] if listing.path.startswith(base.path) else ""
        if suffix:
            endpoint = endpoint.rstrip("/") + suffix
            return endpoint + (("?" + listing.query) if listing.query else "")
        return self.models_url

    def public(self) -> dict:
        supports_streaming = self.supports_streaming_override
        if supports_streaming is None:
            supports_streaming = self.protocol in {"openai", "anthropic", "gemini", "ollama"}
        return {
            "id": self.id, "name": self.name, "base_url": self.base_url,
            "models_url": self.models_url, "protocol": self.protocol,
            "group": self.group,
            "auth": self.auth, "key_env": self.key_env, "docs": self.docs,
            "pricing": self.pricing, "regions": list(self.regions),
            "regional_base_urls": dict(self.regional_base_urls), "note": self.note,
            "supports_chat": self.protocol != "catalog-only",
            "supports_streaming": supports_streaming,
            "supports_discovery": self.models_url is not None or self.protocol == "agy-cli",
            "keyless_model_discovery": self.keyless_model_discovery,
            "discovery": "api" if self.models_url else
                         ("cli" if self.protocol in {"copilot-cli", "agy-cli"} else "manual"),
        }


def _validate_endpoint(url: str, *, local: bool) -> None:
    parts = urlsplit(url)
    if parts.scheme != ("http" if local else "https"):
        raise RegistryError("invalid provider URL scheme")
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise RegistryError("invalid provider URL")
    if local and (parts.hostname not in {"localhost", "127.0.0.1", "::1"}):
        raise RegistryError("local URLs must be loopback-only")
    if not local and parts.port not in (None, 443):
        raise RegistryError("public provider URLs must use 443")


def _provider_group(provider_id: str) -> str:
    if provider_id in {"ollama-local", "lm-studio-local"}:
        return "local"
    if provider_id in {"github-copilot-cli", "agy"}:
        return "subscription"
    if provider_id in {"openrouter", "opencode-go", "opencode-zen", "command-code"}:
        return "aggregator"
    if provider_id in {"kimi", "glm", "minimax", "volcengine-ark",
                       "tencent-tokenhub", "alibaba", "siliconflow"}:
        return "regional"
    return "cloud"


@lru_cache(maxsize=1)
def _registry() -> dict[str, Provider]:
    raw = json.loads(files("aicore").joinpath("providers.json").read_text(encoding="utf-8"))
    if raw.get("schema_version") != 1:
        raise RegistryError("unsupported registry schema version")
    result: dict[str, Provider] = {}
    for entry in raw["providers"]:
        local = entry["id"] in {"ollama-local", "lm-studio-local"}
        protocol = entry["protocol"]
        base_url = entry.get("base_url")
        if protocol in {"copilot-cli", "agy-cli"}:
            if (base_url is not None or entry.get("models_url") is not None or
                    entry.get("auth") != "cli" or entry.get("key_env") != ""):
                raise RegistryError("invalid CLI provider profile")
            if protocol == "agy-cli" and entry.get("supports_streaming") is not False:
                raise RegistryError("Antigravity CLI streaming must be disabled")
        elif not isinstance(base_url, str) or not base_url:
            raise RegistryError("provider base_url is required")
        urls = [*( [base_url] if base_url else []), *(entry.get("regional_base_urls") or {}).values()]
        if entry.get("models_url"):
            urls.append(entry["models_url"])
        for url in urls:
            _validate_endpoint(url, local=local)
        item = Provider(
            id=entry["id"], name=entry["name"], base_url=entry["base_url"],
            models_url=entry.get("models_url"), protocol=protocol,
            auth=entry["auth"], key_env=entry["key_env"], docs=entry["docs"],
            pricing=entry["pricing"], regions=tuple(entry.get("regions", [])),
            regional_base_urls=entry.get("regional_base_urls", {}),
            keyless_model_discovery=bool(entry.get("keyless_model_discovery", False)),
            supports_streaming_override=entry.get("supports_streaming"),
            group=_provider_group(entry["id"]),
            note=entry.get("note", ""),
        )
        if item.id in result:
            raise RegistryError("duplicate provider: " + item.id)
        result[item.id] = item
    return result


def list_providers() -> list[Provider]:
    return list(_registry().values())


def get_provider(provider_id: str) -> Provider:
    try:
        return _registry()[provider_id]
    except KeyError as exc:
        raise RegistryError("unknown provider: " + provider_id) from exc
