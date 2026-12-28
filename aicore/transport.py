"""Small, dependency-free JSON transport. No redirects; bounded responses.

The transport is injectable, so adapters can be contract tested without real
keys or live requests. Upstream response bodies are never included in errors.
"""
from __future__ import annotations

import calendar
import gzip
import io
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from typing import Any

from .errors import InvalidRequest, ProviderUnavailable, UpstreamError
from . import __version__

MAX_RESPONSE_BYTES = 2_000_000


def _retry_after(value: str) -> tuple[int | None, int | None]:
    """Return delay and optional absolute HTTP deadline. Bound conversion before int()."""
    value = value.strip(" \t")
    if value.isascii() and value.isdecimal():
        digits = value.lstrip("0") or "0"
        maximum = (1 << 63) - 1
        return (maximum if len(digits) > 19 else min(int(digits), maximum)), None
    # Restrict the permissive mail parser to HTTP-date shapes (RFC 9110 §5.6.7).
    if not re.fullmatch(
            r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), [0-9]{2} [A-Za-z]{3} [0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} GMT"
            r"|(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), [0-9]{2}-[A-Za-z]{3}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} GMT"
            r"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) [A-Za-z]{3} [ 0-9][0-9] [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4})", value):
        return None, None
    try:
        date = parsedate_to_datetime(value)
        now = int(time.time())
        if "-" in value:
            year = time.gmtime(now).tm_year
            date = date.replace(year=year + 50 - (year + 50 - date.year) % 100)
        deadline = calendar.timegm(date.utctimetuple())
        return max(0, deadline - now), deadline
    except (ValueError, OverflowError, TypeError):
        return None, None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Transport:
    def __init__(self, *, use_proxy: bool = True):
        handlers = [] if use_proxy else [urllib.request.ProxyHandler({})]
        self._opener = urllib.request.build_opener(_NoRedirect(), *handlers)

    def open(self, method: str, url: str, *, headers: dict | None = None,
             body: dict | None = None, timeout: int = 20):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise InvalidRequest("invalid upstream URL")
        if parts.scheme == "http" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise InvalidRequest("plaintext upstream requests must stay on loopback")
        if parts.username or parts.password:
            raise InvalidRequest("upstream URL must not contain credentials")
        data = None
        request_headers = {"Accept": "application/json",
                           "User-Agent": "ai-core/" + __version__ + " (+https://github.com/blackkcold/ai-core)",
                           **(headers or {})}
        if body is not None:
            try:
                data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise InvalidRequest("invalid JSON request payload") from exc
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
            retry, deadline = _retry_after(retry_after)
            exc.close()
            raise UpstreamError(exc.code, retry_after=retry, retry_at=deadline) from None
        except (socket.timeout, TimeoutError, urllib.error.URLError, OSError):
            raise ProviderUnavailable("upstream connection failed") from None

    def request_json(self, method: str, url: str, *, headers: dict | None = None,
                     body: dict | None = None, timeout: int = 20, max_bytes: int = MAX_RESPONSE_BYTES,
                     observe_json=None, observe_headers=None) -> dict:
        with self.open(method, url, headers=headers, body=body, timeout=timeout) as response:
            if not 1 <= max_bytes <= 24_000_000:
                raise InvalidRequest("invalid upstream response size budget")
            payload = response.read(max_bytes + 1)
            if len(payload) > max_bytes:
                raise InvalidRequest("upstream response exceeds configured size budget")
            if response.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
                        payload = stream.read(max_bytes + 1)
                except (OSError, EOFError):
                    raise ProviderUnavailable("invalid compressed upstream JSON") from None
                if len(payload) > max_bytes:
                    raise InvalidRequest("decompressed upstream JSON exceeds size budget")
            try:
                result = json.loads(payload.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ProviderUnavailable("upstream returned invalid JSON") from None
            if not isinstance(result, dict):
                raise ProviderUnavailable("upstream returned non-object JSON")
            if observe_headers is not None:
                observe_headers(response.headers)
            if observe_json is not None:
                observe_json(payload)
            return result
