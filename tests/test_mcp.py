import unittest
from unittest.mock import patch
from aicore.mcp import MCPServer
from aicore.service import Service
from aicore.settings import Settings
from aicore.store import Store


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.mcp = MCPServer(Service(Settings(), store=self.store,
                         fetcher=lambda url: {"url": url, "text": "sample"}))
    def tearDown(self):
        self.store.close()

    def call(self, method, params=None):
        return self.mcp.handle({"jsonrpc": "2.0", "id": 10, "method": method,
                                "params": params or {}})

    def test_initialize(self):
        result = self.call("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])

    def test_tool_catalog(self):
        names = [x["name"] for x in self.call("tools/list")["result"]["tools"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue({"web_search", "web_fetch", "list_models", "chat", "generate_setup"} <= set(names))

    def test_chat_and_search_schemas_match_gateway_options(self):
        tools = self.call("tools/list")["result"]["tools"]
        catalog = {tool["name"]: tool["inputSchema"] for tool in tools}
        search_properties = catalog["web_search"]["properties"]
        self.assertEqual(search_properties["max_attempts"], {
            "type": "integer", "minimum": 1, "maximum": 6})
        chat_properties = catalog["chat"]["properties"]
        self.assertEqual(chat_properties["reasoning_effort"]["enum"], [
            "auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"])
        self.assertEqual(chat_properties["session_id"]["maxLength"], 256)
        self.assertIn("pattern", chat_properties["session_id"])
        self.assertEqual(chat_properties["region"]["type"], "string")

    def test_chat_forwards_new_provider_options_without_network(self):
        arguments = {"provider": "opencode-go", "model": "mock-model",
                     "messages": [{"role": "user", "content": "hello"}],
                     "reasoning_effort": "high", "session_id": "mcp:session-1",
                     "region": "regional-route"}
        with patch.object(self.mcp.service.chat, "chat", return_value={"ok": True}) as chat:
            result = self.mcp.call_tool("chat", arguments)
        self.assertEqual(result, {"ok": True})
        chat.assert_called_once_with({**arguments, "stream": False}, tenant="mcp")

    def test_agy_mcp_chat_accepts_explicit_false_stream_without_network(self):
        class OfflineAgy:
            def __init__(self):
                self.calls = []

            def chat(self, request):
                self.calls.append(request)
                return {"id": "chatcmpl-offline", "object": "chat.completion",
                        "provider": "agy", "model": request["model"],
                        "choices": [{"index": 0, "message": {"role": "assistant",
                                      "content": "offline"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": None, "completion_tokens": None,
                                  "total_tokens": None, "known": False}}

        self.mcp.service.chat.daily_limit = 1
        adapter = OfflineAgy()
        self.mcp.service.chat.agy_cli = adapter
        result = self.mcp.call_tool("chat", {
            "provider": "agy", "model": "gemini-4-hydrogen-medium",
            "messages": [{"role": "user", "content": "hello"}]})
        self.assertEqual(result["choices"][0]["message"]["content"], "offline")
        self.assertEqual(adapter.calls[0]["stream"], False)

    def test_free_model_catalog_reuses_store_cache(self):
        expected = {"local": [], "cloud": []}
        with patch("aicore.mcp.free_catalog", return_value=expected) as free_catalog:
            self.assertEqual(self.mcp.call_tool("free_models", {}), expected)
        free_catalog.assert_called_once_with(
            self.mcp.service.chat.transport, store=self.store, tenant="mcp")

    def test_malformed_params_return_invalid_params_not_internal_error(self):
        for malformed in ("not-an-object", [], 7):
            response = self.mcp.handle({"jsonrpc": "2.0", "id": 14,
                                        "method": "tools/call", "params": malformed})
            self.assertEqual(response["error"]["code"], -32602)
        response = self.mcp.handle({"jsonrpc": "2.0", "id": 15,
                                    "method": "tools/list", "params": {"_meta": []}})
        self.assertEqual(response["error"]["code"], -32602)
        invalid_arguments = self.call("tools/call", {"name": "chat", "arguments": []})["result"]
        self.assertTrue(invalid_arguments["isError"])

    def test_modern_discovery_and_tools(self):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1.0"}}
        req = lambda method, params: self.mcp.handle({
            "jsonrpc": "2.0", "id": "modern", "method": method,
            "params": {"_meta": meta, **params}})
        discovery = req("server/discover", {})["result"]
        self.assertIn("2026-07-28", discovery["supportedVersions"])
        self.assertEqual(discovery["resultType"], "complete")
        tools = req("tools/list", {})["result"]
        self.assertEqual(tools["resultType"], "complete")
        self.assertEqual((tools["ttlMs"], tools["cacheScope"]), (0, "private"))
        self.assertEqual((discovery["ttlMs"], discovery["cacheScope"]), (300000, "public"))
        self.assertEqual(self.call("tools/list")["result"], {"tools": tools["tools"]})
        self.assertIn("free_models", [x["name"] for x in tools["tools"]])
        search = req("tools/call", {"name": "web_fetch",
            "arguments": {"url": "https://example.org/"}})["result"]
        self.assertEqual(search["resultType"], "complete")

    def test_recoverable_tool_error_uses_negotiated_result(self):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {}}
        call = {"name": "chat", "arguments": {"messages": []}}
        legacy = self.call("tools/call", call)["result"]
        modern = self.call("tools/call", {**call, "_meta": meta})["result"]
        self.assertEqual(set(legacy), {"content", "isError"})
        self.assertTrue(legacy["isError"])
        self.assertEqual(modern.pop("resultType"), "complete")
        self.assertEqual(modern.pop("_meta")["io.modelcontextprotocol/serverInfo"]["name"], "ai-core")
        self.assertEqual(legacy, modern)
        with patch.object(self.mcp, "call_tool", side_effect=RuntimeError("hidden")):
            reply = self.call("tools/call", {**call, "_meta": meta})
        self.assertEqual(reply, {"id": 10, "jsonrpc": "2.0",
                                 "error": {"code": -32603, "message": "internal error"}})

    def test_modern_version_guard(self):
        req = {"jsonrpc": "2.0", "id": 12, "method": "tools/list",
               "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2099-01-01",
                                    "io.modelcontextprotocol/clientCapabilities": {}}}}
        error = self.mcp.handle(req)["error"]
        self.assertEqual(error["code"], -32022)

    def test_notification_no_reply(self):
        self.assertIsNone(self.mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_fetch(self):
        result = self.call("tools/call", {"name": "web_fetch",
                   "arguments": {"url": "https://example.org/"}})["result"]
        self.assertEqual(result["structuredContent"]["text"], "sample")

    def test_bad_tool_is_error_result(self):
        result = self.call("tools/call", {"name": "unknown", "arguments": {}})["result"]
        self.assertTrue(result["isError"])

    def test_missing_method(self):
        self.assertEqual(self.call("unknown")["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
