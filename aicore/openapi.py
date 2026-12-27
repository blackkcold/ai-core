"""OpenAPI 3.1 schema for generated integration clients.

All protected routes use bearer auth or X-AI-Core-Token, with optional
X-AI-Core-Project identifying sub-usage only for the master token.
"""
from __future__ import annotations

from . import __version__


def search_request_schema() -> dict:
    return {"type": "object", "required": ["query"], "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 600},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        "provider": {"type": "string"},
        "language": {"type": "string"},
        "category": {"type": "string", "enum": ["general", "research", "news", "developer", "books"]},
        "recency": {"type": ["string", "null"], "enum": ["24h", "7d", "30d", "90d", "1y", None]},
        "mode": {"type": "string", "enum": ["free-first", "deep"]},
        "max_attempts": {"type": "integer", "minimum": 1, "maximum": 6}}}


def spec() -> dict:
    schemas = {
        "ChatMessage": {"type": "object", "required": ["role"], "properties": {
            "role": {"type": "string", "enum": ["system", "developer", "user", "assistant", "tool"]},
            "content": {"oneOf": [{"type": "string"}, {"type": "array"}, {"type": "null"}]},
            "tool_calls": {"type": "array", "items": {"type": "object"}},
            "tool_call_id": {"type": "string"},
            "reasoning_content": {"type": ["string", "null"]},
            "encrypted_content": {"type": ["string", "null"]}}},
        "ChatRequest": {"type": "object", "required": ["messages"], "properties": {
            "provider": {"type": "string"}, "model": {"type": "string"},
            "messages": {"type": "array", "items": {"$ref": "#/components/schemas/ChatMessage"}},
            "max_tokens": {"type": "integer", "minimum": 1, "maximum": 8192},
            "temperature": {"type": "number", "minimum": 0, "maximum": 2},
            "stream": {"type": "boolean"},
            "tools": {"type": "array", "items": {"type": "object"}},
            "reasoning_effort": {"type": "string", "enum": ["auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"]},
            "session_id": {"type": "string", "minLength": 1, "maxLength": 256, "pattern": "^[!-~](?:[ -~]{0,254}[!-~])?$",
                           "description": "Stable conversation ID. Command Code: printable ASCII 1..256, no edge whitespace or placeholder literals; omission creates one-shot UUID. Other providers: [A-Za-z0-9_.:-] 1..180."},
            "region": {"type": "string"}}},
        "SearchRequest": search_request_schema(),
        "SearchEvent": {"type": "object", "required": ["version", "seq", "kind"],
            "properties": {"version": {"const": 1}, "seq": {"type": "integer", "minimum": 0},
                "kind": {"enum": ["started", "provider", "result", "error"]},
                "provider": {"type": "string"}, "status": {"type": "string"},
                "code": {"type": "string"}, "result": {"$ref": "#/components/schemas/SearchResponse"}},
            "oneOf": [{"properties": {"kind": {"const": kind}}, "required": fields}
                      for kind, fields in (("started", []), ("provider", ["provider", "status"]),
                                           ("result", ["result"]), ("error", ["code"]))]},
        "FetchRequest": {"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "format": "uri", "maxLength": 4096}}},
        "SearchHit": {"type": "object", "properties": {
            "url": {"type": "string", "format": "uri"}, "title": {"type": "string"},
            "snippet": {"type": "string"}, "published_at": {"type": ["string", "null"]},
            "provider": {"type": "string"}, "rank": {"type": "integer"},
            "evidence_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            "sources": {"type": "array", "items": {"type": "object",
                "required": ["url", "provider", "rank"], "properties": {
                    "url": {"type": "string"}, "provider": {"type": "string"}, "rank": {"type": "integer"}}}},
            "inline_content": {"type": ["string", "null"]}}},
        "SearchResponse": {"type": "object", "properties": {
            "query": {"type": "string"}, "hits": {"type": "array", "items": {"$ref": "#/components/schemas/SearchHit"}},
            "providers": {"type": "array", "items": {"type": "string"}},
            "attempts": {"type": "integer"}, "cached": {"type": "boolean"},
            "failures": {"type": "array", "items": {"type": "object"}},
            "date_filter_note": {"type": ["string", "null"]},
            "warnings": {"type": "array", "items": {"type": "string"}}}},
        "Error": {"type": "object", "properties": {"error": {"type": "object",
            "properties": {"code": {"type": "string"}, "message": {"type": "string"}}}}},
    }
    json_response = {"description": "JSON", "content": {
        "application/json": {"schema": {"type": "object"}}}}
    def operation(label, *, body=None, parameters=None, responses=None, security=None):
        item = {"summary": label, "responses": responses or {
            "200": json_response, "401": {"description": "Unauthorized"},
            "422": {"description": "Invalid request"},
            "429": {"description": "Local budget reached"}, "503": {"description": "Unavailable"}}}
        if body:
            item["requestBody"] = {"required": True, "content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/" + body}}}}
        if parameters:
            item["parameters"] = parameters
        if security is not None:
            item["security"] = security
        return item
    def query(name, required=False):
        return {"name": name, "in": "query", "required": required,
                "schema": {"type": "string"}}
    def path(name):
        return {"name": name, "in": "path", "required": True,
                "schema": {"type": "string"}}
    paths = {
        "/healthz": {"get": operation("Minimal public health check", security=[])},
        "/v1/providers": {"get": operation("Provider profiles and official endpoints")},
        "/v1/search/providers": {"get": operation("Search providers and local quota state")},
        "/v1/models": {"get": operation("Provider API model listing",
                                     parameters=[query("provider"), query("refresh"), query("region")])},
        "/v1/models/reference": {"get": operation("Explicit Models.dev community reference",
                                     parameters=[query("provider", True), query("refresh")])},
        "/v1/providers/{provider}/setup": {"get": operation("Credential-free integration code",
            parameters=[path("provider"), query("language"), query("model"), query("mode")])},
        "/v1/providers/{provider}/capabilities": {"get": operation("Provider and on-demand per-model capabilities",
            parameters=[path("provider"), query("model"), query("region")])},
        "/v1/tools/web_search": {"post": operation("Quota-guarded web search", body="SearchRequest")},
        "/v1/tools/web_search/events": {"post": operation(
            "Retrieval v1 events", body="SearchRequest", responses={
                "200": {"description": "SSE JSON SearchEvent frames followed by [DONE]",
                        "content": {"text/event-stream": {"schema": {"type": "string"},
                            "x-event-schema": {"$ref": "#/components/schemas/SearchEvent"}}}},
                "401": {"description": "Unauthorized"}, "422": {"description": "Invalid request"}})},
        "/v1/tools/web_fetch": {"post": operation("Pinned-IP public HTTPS page extraction", body="FetchRequest")},
        "/v1/chat/completions": {"post": operation("Text chat, tool calls or normalized SSE", body="ChatRequest")},
        "/v1/usage": {"get": operation("Tenant-specific search and model usage")},
        "/v1/free/models": {"get": operation("Local no-key and account-key free tier model discovery",
            parameters=[query("refresh")])},
        "/v1/connections/{provider}/test": {"post": operation("Explicit model discovery test",
            parameters=[path("provider"), query("region")])},
    }
    paths["/v1/tools/web_search"]["post"]["responses"]["200"] = {
        "description": "Retrieval result", "content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/SearchResponse"}}}}
    return {
        "openapi": "3.1.0",
        "info": {"title": "AI Core API", "version": __version__,
                 "description": "Opt-in, budgeted AI and search gateway. Model references and local counts do not establish billing."},
        "servers": [{"url": "http://127.0.0.1:8765"}],
        "security": [{"bearerAuth": []}, {"projectToken": []}],
        "components": {"securitySchemes": {
            "bearerAuth": {"type": "http", "scheme": "bearer"},
            "projectToken": {"type": "apiKey", "in": "header", "name": "X-AI-Core-Token"}},
            "schemas": schemas},
        "paths": paths,
    }
