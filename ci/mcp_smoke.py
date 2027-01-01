"""Installed stdio check. Optional upstream schema only in a separate SDK lab."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "probe", "version": "1"}}
DIGEST = "6293cdfe015c14bd36eda4b1331ce37bda377609e58ed6d09d16f28e7d3c7ad4"


def inventory(cli, modern):
    meta = {"_meta": META} if modern else {}
    first = ("server/discover", meta) if modern else ("initialize", {
        "protocolVersion": "2025-11-25", "clientInfo": META["io.modelcontextprotocol/clientInfo"],
        "capabilities": {}})
    requests = [first, ("tools/list", meta),
                ("tools/call", {**meta, "name": "list_providers", "arguments": {}})]
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
             for i, (method, params) in enumerate(requests, 1)]
    if not modern:
        lines.insert(1, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    data = subprocess.check_output([cli], input=("\n".join(lines) + "\n").encode(), timeout=20,
                                   env={**os.environ, "AI_CORE_STATE_DB": ":memory:"})
    replies = [json.loads(line) for line in data.splitlines()]
    assert [(r["jsonrpc"], r["id"]) for r in replies] == [("2.0", i) for i in (1, 2, 3)]
    return [r["result"] for r in replies]


def check(cli, schema=None, legacy=None):
    init, old, providers = inventory(cli, False)
    discover, listing, current = inventory(cli, True)
    assert init["protocolVersion"] == "2025-11-25"
    assert (discover["ttlMs"], discover["cacheScope"]) == (300000, "public")
    assert (listing["ttlMs"], listing["cacheScope"]) == (0, "private")
    assert listing["resultType"] == "complete"
    assert old == {"tools": listing["tools"]}
    assert [t["name"] for t in old["tools"]] == [
        "web_search", "web_fetch", "list_providers", "list_models", "list_model_reference",
        "free_models", "chat", "generate_setup"]
    assert not current["isError"] and current["structuredContent"] == providers["structuredContent"]
    requests = []
    for meta in ({}, META):
        for name, arguments in (("list_providers", {}), ("chat", {"messages": []})):
            requests.append(("tools/call", {"name": name, "arguments": arguments, "_meta": meta}))
    requests.extend([("tools/call", {"_meta": []}), ("no/such/method", {"_meta": META}),
                     ("tools/call", {"_meta": {**META, "io.modelcontextprotocol/protocolVersion": "unknown"}})])
    payload = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n"
                      for i, (method, params) in enumerate(requests, 1))
    data = subprocess.check_output([cli], input=payload.encode(), timeout=20,
                                   env={**os.environ, "AI_CORE_STATE_DB": ":memory:"})
    replies = [json.loads(line) for line in data.splitlines()]
    assert len(replies) == len(requests)
    for i, reply in enumerate(replies, 1):
        assert reply["id"] == i and reply["jsonrpc"] == "2.0"
        if i > 4:
            assert set(reply) == {"id", "jsonrpc", "error"}
            assert reply["error"]["code"] == (-32602, -32601, -32022)[i-5]
            continue
        assert set(reply) == {"id", "jsonrpc", "result"}
        result = reply["result"]
        assert result["isError"] is (i % 2 == 0)
        assert result["content"][0]["type"] == "text"
        if result["isError"]:
            assert "messages" in result["content"][0]["text"]
            assert "structuredContent" not in result
        else:
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        if i > 2:
            assert result["resultType"] == "complete"
            assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "ai-core"
        else:
            assert "resultType" not in result and "_meta" not in result
    if schema:
        from jsonschema import Draft202012Validator
        raw = Path(schema).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == DIGEST
        doc = json.loads(raw)
        for kind, result in (("DiscoverResult", discover), ("ListToolsResult", listing)):
            Draft202012Validator({**doc, "$ref": "#/$defs/" + kind}).validate(result)
        for reply in replies[2:]:
            Draft202012Validator({**doc, "$ref": "#/$defs/JSONRPCResponse"}).validate(reply)
        for reply in replies[2:4]:
            Draft202012Validator({**doc, "$ref": "#/$defs/CallToolResult"}).validate(reply["result"])
        print("Pinned MCP 2026-07-28 schema passed")
        if legacy:
            raw = Path(legacy).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == "1ffe4c5577974012f5fa02af14ea88df4b7146679df1abaaad497c8d9230ca8a"
            doc = json.loads(raw)
            Draft202012Validator({**doc, "$ref": "#/$defs/ListToolsResult"}).validate(old)
            for reply in replies[:2]:
                Draft202012Validator({**doc, "$ref": "#/$defs/JSONRPCResponse"}).validate(reply)
                Draft202012Validator({**doc, "$ref": "#/$defs/CallToolResult"}).validate(reply["result"])
            print("Pinned MCP 2025-11-25 schema passed")
    print("Installed MCP modern and legacy stdio envelopes passed", flush=True)


if __name__ == "__main__":
    check(*sys.argv[1:])
