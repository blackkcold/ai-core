"""Exercise the b3333a9 wire formats without relying on event fixtures."""
import http.client
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

from aicore import mcp
from aicore.service import Service
from aicore.settings import Settings
from aicore.store import Store


class LegacySearchTests(unittest.TestCase):
    def test_http_and_stdio_normalization_warnings_and_tenant_cache(self):
        settings = Settings(port=0, token="X" * 32, search_enabled=("firecrawl",),
                            search_daily_limits={"firecrawl": 2})
        transport = Mock()
        transport.request_json.return_value = {"data": {"web": [
            {"url": "https://example.org/old", "date": "2001-01-01"},
            {"url": "https://EXAMPLE.org/page#fragment", "title": "<b>Example</b>",
             "description": "Research &amp; development", "rawContent": "<p>Text</p>"},
        ]}}
        store = Store()
        self.addCleanup(store.close)
        service = Service(settings, store, transport=transport)
        request = {"query": "  sample  ", "provider": "firecrawl", "recency": "90d"}

        def check(cold, warm):
            self.assertEqual(cold["query"], "sample")
            self.assertEqual(cold["providers"], ["firecrawl"])
            self.assertEqual(cold["failures"], [])
            self.assertEqual(cold["warnings"], [
                "firecrawl: no equivalent upstream 90-day filter; locally filtered dated results"])
            self.assertEqual(cold["date_filter_note"],
                             "Undated results may not satisfy the requested recency")
            self.assertIs(cold["cached"], False)
            self.assertEqual(cold["attempts"], 1)
            hit, = cold["hits"]
            legacy = {"url": "https://example.org/page", "title": "Example",
                      "snippet": "Research & development", "inline_content": "Text",
                      "published_at": None, "provider": "firecrawl", "rank": 2}
            self.assertEqual({key: hit[key] for key in legacy}, legacy)
            self.assertEqual(warm, dict(cold, cached=True, attempts=0))

        with service.serve() as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            responses = []
            try:
                for _ in range(2):
                    conn = http.client.HTTPConnection(*server.server_address, timeout=4)
                    try:
                        conn.request("POST", "/v1/tools/web_search", json.dumps(request),
                                     {"Authorization": "Bearer " + settings.token,
                                      "Content-Type": "application/json"})
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200)
                        responses.append(json.load(response))
                    finally:
                        conn.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)
        check(*responses)
        self.assertEqual(transport.request_json.call_count, 1)

        # Use the real newline-delimited stdio loop and JSON-RPC tools/call.
        lines = [json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                             "params": {"name": "web_search", "arguments": request}})
                 for n in (1, 2)]
        output = io.StringIO()
        with patch.object(mcp, "Service", return_value=service), \
                patch.object(mcp.Settings, "from_env", return_value=settings), \
                patch("sys.stdin", io.StringIO("\n".join(lines) + "\n")), \
                patch("sys.stdout", output):
            mcp.main()
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([row["id"] for row in records], [1, 2])
        values = []
        for record in records:
            self.assertEqual(record["jsonrpc"], "2.0")
            result = record["result"]
            self.assertIs(result["isError"], False)
            item, = result["content"]
            self.assertEqual(item["type"], "text")
            self.assertEqual(json.loads(item["text"]), result["structuredContent"])
            values.append(result["structuredContent"])
        check(*values)
        self.assertEqual(responses, values)
        self.assertEqual(transport.request_json.call_count, 2)
        for call in transport.request_json.call_args_list:
            self.assertNotIn("tbs", call.kwargs["body"])
            self.assertEqual(call.kwargs["headers"], {})
