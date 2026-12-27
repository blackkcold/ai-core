"""Dependency-free Python client for the optional AI Core HTTP gateway."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request


class AICoreClient:
    def __init__(self, base_url: str | None = None, token: str | None = None,
                 project: str | None = None, timeout: int = 90):
        self.base_url = (base_url or os.getenv("AI_CORE_URL", "http://127.0.0.1:8765")).rstrip("/")
        self.token = token if token is not None else os.getenv("AI_CORE_TOKEN", "")
        self.project = project
        self.timeout = timeout

    def _open(self, path: str, data: dict | None = None, *, accept="application/json"):
        if not path.startswith("/v1/"):
            raise ValueError("only versioned /v1 routes are allowed")
        url = self.base_url + path
        headers = {"Accept": accept}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self.project:
            headers["X-AI-Core-Project"] = self.project
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                         headers=headers, method="POST" if data is not None else "GET")
        try:
            return urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise RuntimeError("AI Core returned HTTP " + str(status)) from None

    def _send(self, path: str, data: dict | None = None):
        with self._open(path, data) as response:
            return json.load(response)

    def search_events(self, request: dict):
        """Read the gateway's single-line JSON event frames."""
        with self._open("/v1/tools/web_search/events", request,
                        accept="text/event-stream") as response:
            for line in response:
                if line.startswith(b"data:"):
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        return
                    yield json.loads(data)
            raise RuntimeError("incomplete search stream")

    def providers(self):
        return self._send("/v1/providers")

    def search_providers(self):
        return self._send("/v1/search/providers")

    def models(self, provider: str, refresh: bool = False, region: str | None = None):
        values = {"provider": provider, "refresh": "1" if refresh else "0"}
        if region:
            values["region"] = region
        query = urllib.parse.urlencode(values)
        return self._send("/v1/models?" + query)

    def model_capabilities(self, provider: str, model: str | None = None,
                           region: str | None = None):
        values = {}
        if model:
            values["model"] = model
        if region:
            values["region"] = region
        query = urllib.parse.urlencode(values)
        return self._send("/v1/providers/" + urllib.parse.quote(provider, safe="") +
                          "/capabilities" + ("?" + query if query else ""))

    def search(self, query: str, *, limit: int = 6, provider: str | None = None,
               mode="free-first", category: str = "general", language: str | None = None,
               recency: str | None = None, max_attempts: int = 3):
        body = {"query": query, "max_attempts": max_attempts, "limit": limit, "mode": mode, "category": category}
        if language:
            body["language"] = language
        if recency:
            body["recency"] = recency
        if provider:
            body["provider"] = provider
        return self._send("/v1/tools/web_search", body)

    def fetch(self, url: str):
        return self._send("/v1/tools/web_fetch", {"url": url})

    def free_models(self, refresh: bool = False):
        return self._send("/v1/free/models" + ("?refresh=1" if refresh else ""))

    def chat(self, provider: str = "auto", model: str = "auto",
             messages: list[dict] | None = None, **kwargs):
        return self._send("/v1/chat/completions", {
            "provider": provider, "model": model, "messages": messages or [], **kwargs})

    def usage(self):
        return self._send("/v1/usage")
