"""Reviewed search registry, provider protocols and hit normalization."""
from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timezone, timedelta
from html import unescape
from typing import TYPE_CHECKING
from urllib.parse import urlencode, urlsplit, urlunsplit

from .errors import InvalidRequest, MissingCredential
from .transport import Transport
if TYPE_CHECKING:
    from .search import SearchQuery

from .search_free import PUBLIC_SEARCH, search_public
from .search_extra import EXTRA_SEARCH, search_extra


SEARCH_PROVIDERS = {
    "tavily": {"endpoint": "https://api.tavily.com/search", "env": "TAVILY_API_KEY",
               "auth": "optional", "docs": "https://docs.tavily.com/documentation/api-reference/endpoint/search"},
    "firecrawl": {"endpoint": "https://api.firecrawl.dev/v2/search", "env": "FIRECRAWL_API_KEY",
                  "auth": "optional", "docs": "https://docs.firecrawl.dev/api-reference/v2-endpoint/search"},
    "tinyfish": {"endpoint": "https://api.search.tinyfish.ai", "env": "TINYFISH_API_KEY",
                 "auth": "required", "docs": "https://tinyfish.ai/"},
    "exa": {"endpoint": "https://api.exa.ai/search", "env": "EXA_API_KEY",
            "auth": "required", "docs": "https://docs.exa.ai/reference/search"},
    "parallel": {"endpoint": "https://api.parallel.ai/v1/search", "env": "PARALLEL_API_KEY",
                 "auth": "required", "docs": "https://docs.parallel.ai/api-reference/search-api/search"},
    "brave": {"endpoint": "https://api.search.brave.com/res/v1/web/search", "env": "BRAVE_API_KEY",
              "auth": "required", "docs": "https://api-dashboard.search.brave.com/app/documentation/web-search"},
}
for _public_id, _source in PUBLIC_SEARCH.items():
    SEARCH_PROVIDERS[_public_id] = {
        "endpoint": _source["endpoint"], "env": "", "auth": "none",
        "docs": _source["docs"], "categories": _source["categories"],
        "supports_recency": _source["recency"], "keyless": True,
    }

SEARCH_PROVIDERS.update(EXTRA_SEARCH)

DEFAULT_ORDER = (
    "you-free-mcp", "wikipedia", "hackernews", "openalex", "crossref", "europepmc",
    "stackoverflow", "openlibrary", "tavily", "firecrawl",
    "tinyfish", "parallel", "exa", "brave",
    "perplexity", "you", "jina", "newsapi", "searxng",
)
RECENCY_DAYS = {"24h": 1, "7d": 7, "30d": 30, "90d": 90, "1y": 365}
_REGEX_TAG = re.compile(r"<[^>]*>")


def list_search_providers() -> list[dict]:
    return [{"id": k, **dict(v)} for k, v in SEARCH_PROVIDERS.items()]


def _text(value, length=4000) -> str:
    if not isinstance(value, str):
        return ""
    text = unescape(_REGEX_TAG.sub(" ", value)).strip()[:length]
    return text.encode("utf-8", "replace").decode("utf-8")


def _public_url(value) -> str | None:
    if not isinstance(value, str) or len(value) > 4096 or "\\" in value or any(
            c.isspace() or ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value):
        return None
    try:
        p = urlsplit(value)
        if p.scheme not in {"http", "https"} or not p.hostname or "@" in p.netloc or p.port == 0:
            return None
        host = p.hostname.rstrip(".")
        if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
            return None
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global or ip.is_multicast:
                return None
        except ValueError:
            pass
        return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))
    except ValueError:
        return None


def _get(obj, *keys):
    for key in keys:
        if isinstance(obj, dict):
            obj = obj.get(key)
        else:
            return None
    return obj


def _hits(provider: str, rows: list) -> list[dict]:
    results = []
    for index, item in enumerate(rows or []):
        if len(results) >= 20:
            break
        if not isinstance(item, dict):
            continue
        url = _public_url(item.get("url"))
        if not url:
            continue
        item_text = item.get("snippet") or item.get("description") or item.get("content") or ""
        highlights = item.get("highlights") or item.get("excerpts")
        if isinstance(highlights, list) and highlights:
            item_text = "\n".join(str(x) for x in highlights)
        published = (item.get("publishedDate") or item.get("published_date") or
                     item.get("publish_date") or item.get("date") or item.get("page_age"))
        results.append({
            "url": url,
            "title": _text(item.get("title") or url, 500),
            "snippet": _text(item_text),
            "published_at": _text(published, 128) or None,
            "provider": provider,
            "rank": index + 1,
            "inline_content": _text(item.get("raw_content") or item.get("rawContent"), 24000) or None,
        })
    return results


def _call(provider: str, q: SearchQuery, key: str, transport: Transport, timeout: int) -> list[dict]:
    endpoint = SEARCH_PROVIDERS[provider]["endpoint"]
    if provider in PUBLIC_SEARCH:
        return _hits(provider, search_public(provider, q, transport, timeout))
    if provider in EXTRA_SEARCH:
        return _hits(provider, search_extra(provider, q, key, transport, timeout))
    if provider == "tavily":
        headers = {"Authorization": "Bearer " + key} if key else {"X-Tavily-Access-Mode": "keyless"}
        payload = {"query": q.query, "search_depth": "basic", "max_results": q.limit,
                   "include_raw_content": True, "include_answer": False,
                   "topic": "news" if q.recency else "general"}
        if q.recency:
            payload["days"] = RECENCY_DAYS[q.recency]
        data = transport.request_json("POST", endpoint, headers=headers, body=payload, timeout=timeout)
        return _hits(provider, data.get("results", []))
    if provider == "firecrawl":
        headers = {"Authorization": "Bearer " + key} if key else {}
        payload = {"query": q.query, "limit": q.limit}
        tbs = {"24h": "qdr:d", "7d": "qdr:w", "30d": "qdr:m", "1y": "qdr:y"}.get(q.recency)
        if tbs:
            payload["tbs"] = tbs
        data = transport.request_json("POST", endpoint, headers=headers, body=payload, timeout=timeout)
        return _hits(provider, _get(data, "data", "web") or data.get("web") or [])
    if not key:
        raise MissingCredential("missing key for " + provider)
    if provider == "tinyfish":
        params = {"query": q.query}
        if q.language:
            params["language"] = q.language[:2]
        if q.recency:
            params["recency_minutes"] = str(RECENCY_DAYS[q.recency] * 1440)
        data = transport.request_json("GET", endpoint + "?" + urlencode(params),
                                      headers={"X-API-Key": key}, timeout=timeout)
        return _hits(provider, data.get("results", []))[:q.limit]
    if provider == "exa":
        payload = {"query": q.query, "type": "auto", "numResults": q.limit,
                   "contents": {"highlights": True}}
        if q.recency:
            timestamp = datetime.now(timezone.utc) - timedelta(days=RECENCY_DAYS[q.recency])
            payload["startPublishedDate"] = timestamp.isoformat().replace("+00:00", "Z")
        data = transport.request_json("POST", endpoint, headers={"x-api-key": key},
                                      body=payload, timeout=timeout)
        return _hits(provider, data.get("results", []))
    if provider == "parallel":
        data = transport.request_json("POST", endpoint, headers={"x-api-key": key},
                                      body={"objective": q.query, "search_queries": [q.query], "mode": "fast"},
                                      timeout=timeout)
        return _hits(provider, data.get("results", []))[:q.limit]
    if provider == "brave":
        params = {"q": q.query, "count": str(q.limit), "text_decorations": "false"}
        freshness = {"24h": "pd", "7d": "pw", "30d": "pm", "1y": "py"}.get(q.recency)
        if freshness:
            params["freshness"] = freshness
        data = transport.request_json("GET", endpoint + "?" + urlencode(params),
                                      headers={"X-Subscription-Token": key}, timeout=timeout)
        return _hits(provider, _get(data, "web", "results") or [])
    raise InvalidRequest("unknown provider")


def _filter_recency(rows: list[dict], recency: str | None) -> list[dict]:
    if not recency:
        return rows
    cutoff = datetime.now(timezone.utc) - timedelta(days=RECENCY_DAYS[recency])
    result = []
    for item in rows:
        published = item["published_at"]
        if not isinstance(published, str):
            result.append(item)  # unknown date is disclosed, never presented as verified recency
            continue
        try:
            parsed = datetime.fromisoformat(published.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed >= cutoff:
                result.append(item)
        except ValueError:
            result.append(item)
    return result
