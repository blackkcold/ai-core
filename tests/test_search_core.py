import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from aicore import Core, Settings
from aicore.errors import InvalidRequest
from aicore.mcp import MCPServer, TOOLS
from aicore.openapi import spec
from aicore.search_evidence import evidence_id
from aicore.service import Service
from aicore.store import Store


class Fixture:
    def __init__(self):
        self.calls = []

    def request_json(self, method, url, **kwargs):
        self.calls.append(kwargs)
        if "tavily" in url:
            return {"results": [
                {"url": "https://localhost./bad"},
                {"url": "https://u:p@example.org/"},
                {"url": "https://example.org/a?utm_source=x", "title": "测试"},
                {"url": "https://example.org/b"},
            ]}
        return {"data": {"web": [{"url": "https://example.org/a#ref"}]}}


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.settings = Settings(search_enabled=("tavily", "firecrawl"),
                                 search_daily_limits={"tavily": 5, "firecrawl": 5})
        self.fake = Fixture()
        self.core = Core(self.settings, store=self.store, transport=self.fake)
        self.request = {"query": "  demo ", "mode": "deep", "limit": 1}

    def test_ledger_cache_provenance_and_order(self):
        events = list(self.core.search_events(self.request))
        self.assertEqual([e["kind"] for e in events], ["started", "provider", "provider", "result"])
        self.assertEqual([e["seq"] for e in events], list(range(4)))
        self.assertEqual({e["version"] for e in events}, {1})
        result = events[-1]["result"]
        self.assertEqual(result["query"], "demo")
        hit, = result["hits"]
        self.assertEqual(hit["title"], "测试")
        self.assertEqual([(s["provider"], s["rank"]) for s in hit["sources"]],
                         [("tavily", 3), ("firecrawl", 1)])
        self.assertEqual(evidence_id(hit), hit["evidence_id"])
        self.assertNotEqual(evidence_id(dict(hit, title="changed")), hit["evidence_id"])
        self.assertTrue(self.core.search(self.request)["cached"])
        replay = list(self.core.search_events(self.request))
        self.assertEqual(len(replay), 2)
        self.assertEqual(replay[-1]["result"]["attempts"], 0)
        self.assertEqual(len(self.fake.calls), 2)
        self.assertFalse(self.core.search(self.request, tenant="different")["cached"])
        self.core.close()
        self.assertEqual(sum(x["calls"] for x in self.store.usage()), 4)

    def test_cancel_between_sources_does_not_cache_partial(self):
        flag = threading.Event()
        run = self.core.search_events(self.request, cancel=flag)
        next(run)
        self.assertEqual(next(run)["provider"], "tavily")
        flag.set()
        self.assertEqual(list(run), [{"kind": "error", "version": 1, "seq": 2,
                                      "code": "search_cancelled"}])
        self.assertEqual(len(self.fake.calls), 1)
        self.assertFalse(self.core.search(self.request)["cached"])

    def test_portable_fixture(self):
        from examples.embedded_search import FixtureTransport
        root = Path(__file__).resolve().parents[1]
        example = json.loads((root / "contracts/retrieval/v1/example.json").read_text())
        with Core(Settings(state_db=":memory:"), transport=FixtureTransport()) as core:
            self.assertEqual(list(core.search_events(example["request"])), example["events"])

    def test_already_cancelled(self):
        flag = threading.Event()
        flag.set()
        events = list(self.core.search_events(self.request, cancel=flag))
        self.assertEqual(events[-1]["code"], "search_cancelled")
        self.assertEqual(self.store.usage(), [])

    def test_close_before_dispatch(self):
        run = self.core.search_events(self.request)
        next(run)
        run.close()
        self.assertEqual(self.store.usage(), [])

    def test_late_response_discarded_and_counted(self):
        clock = [0]
        def late(*args, **kwargs):
            clock[0] = 30
            return {"results": [{"url": "https://example.org/late"}]}
        with patch("aicore.search.time.monotonic", side_effect=lambda: clock[0]), \
                patch.object(self.fake, "request_json", side_effect=late):
            events = list(self.core.search_events(self.request))
        self.assertEqual(events[-1]["code"], "search_timeout")
        self.assertEqual(self.store.usage()[0]["status"], "search_timeout")
        self.assertFalse(self.core.search(self.request)["cached"])

    def test_invalid_inputs_precede_events(self):
        for key in ("recency", "provider", "mode", "category"):
            with self.assertRaises(InvalidRequest):
                next(self.core.search_events({**self.request, key: []}))
        self.assertEqual(self.fake.calls, [])

    def test_mcp_uses_same_contract_and_tenant_cache(self):
        schema = spec()["components"]["schemas"]["SearchRequest"]
        self.assertEqual(next(t for t in TOOLS if t["name"] == "web_search")["inputSchema"], schema)
        server = MCPServer(Service(self.settings, self.store, transport=self.fake))
        result = server.call_tool("web_search", self.request)
        self.assertEqual(self.core.search(self.request, tenant="mcp")["hits"], result["hits"])
        self.assertEqual(len(self.fake.calls), 2)

    def test_malformed_response_fails_over_without_disclosing_payload(self):
        with patch.object(self.fake, "request_json", side_effect=[
                {"results": 42}, {"data": {"web": [{"url": "https://example.org"}]}}]):
            events = list(self.core.search_events(self.request))
        self.assertEqual(events[1]["status"], "provider_unavailable")
        self.assertEqual(events[-1]["result"]["providers"], ["firecrawl"])
        self.assertNotIn("headers", json.dumps(events))
