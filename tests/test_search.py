import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch

from aicore.errors import BudgetExceeded, InvalidRequest, ProviderUnavailable, UpstreamError
from aicore.search import SearchQuery, SearchRouter
from aicore.settings import Settings
from aicore.store import Store


class FakeTransport:
    def __init__(self, failures=None):
        self.calls = []
        self.failures = failures or {}

    def request_json(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        name = "tavily" if "tavily" in url else "firecrawl" if "firecrawl" in url else (
            "exa" if "exa.ai" in url else "brave" if "brave.com" in url else (
            "parallel" if "parallel.ai" in url else "tinyfish"))
        if name in self.failures:
            raise self.failures[name]
        row = {"url": "https://example.com/a?utm_source=x", "title": "Example",
               "content": "Article snippet"}
        if name == "firecrawl":
            return {"data": {"web": [{"url": "https://example.com/a", "title": "Example",
                                      "description": "Article snippet"}]}}
        return {"results": [row]}

class SearchTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.cfg = replace(Settings(), search_enabled=("tavily", "firecrawl"), search_daily_limits={
            "tavily": 2, "firecrawl": 3, "tinyfish": 2, "parallel": 2,
            "exa": 2, "brave": 2}, search_cache_seconds=3600)

    def tearDown(self):
        self.store.close()

    def test_cache_and_usage(self):
        fake = FakeTransport()
        router = SearchRouter(self.cfg, self.store, fake)
        first = router.search({"query": "test query"})
        second = router.search({"query": "test query"})
        self.assertEqual(first["providers"], ["tavily"])
        self.assertEqual(first["attempts"], 1)
        self.assertTrue(second["cached"])
        self.assertEqual(second["attempts"], 0)
        self.assertEqual(len(fake.calls), 1)

    def test_fallback_429_and_cooldown(self):
        fake = FakeTransport({"tavily": UpstreamError(429, retry_after=120)})
        router = SearchRouter(self.cfg, self.store, fake)
        r = router.search({"query": "fallback"})
        self.assertEqual(r["providers"], ["firecrawl"])
        self.assertEqual(r["attempts"], 2)
        self.assertGreater(self.store.cooldown("tavily"), 0)

    def test_no_metered_by_default_even_with_key(self):
        cfg = replace(self.cfg, search_enabled=("exa",))
        with patch.dict(os.environ, {"EXA_API_KEY": "test_key"}):
            with self.assertRaises(ProviderUnavailable):
                SearchRouter(cfg, self.store, FakeTransport()).search({"query": "test"})

    def test_explicit_keyed_provider(self):
        cfg = replace(self.cfg, search_enabled=("exa",), search_allow_metered=True)
        fake = FakeTransport()
        with patch.dict(os.environ, {"EXA_API_KEY": "test_key"}):
            result = SearchRouter(cfg, self.store, fake).search({"query": "test"})
        self.assertEqual(result["providers"], ["exa"])
        self.assertEqual(fake.calls[0][2]["headers"]["x-api-key"], "test_key")

    def test_90day_firecrawl_does_not_use_30day_upstream(self):
        cfg = replace(self.cfg, search_enabled=("firecrawl",))
        fake = FakeTransport()
        result = SearchRouter(cfg, self.store, fake).search({"query": "months", "recency": "90d"})
        self.assertIn("90-day", result["warnings"][0])
        self.assertNotIn("tbs", fake.calls[0][2]["body"])

    def test_default_disables_key_even_if_set(self):
        fake = FakeTransport()
        with patch.dict(os.environ, {"TAVILY_API_KEY": "key_should_not_be_sent"}):
            SearchRouter(self.cfg, self.store, fake).search({"query": "free"})
        self.assertIn("X-Tavily-Access-Mode", fake.calls[0][2]["headers"])
        self.assertNotIn("Authorization", fake.calls[0][2]["headers"])

    def test_invalid_query(self):
        for body in ({"query": ""}, {"query": "yes", "limit": 0},
                     {"query": "yes", "provider": "fake"},
                     {"query": "yes", "recency": "90 years"}):
            with self.assertRaises(InvalidRequest):
                SearchQuery.parse(body)

    def test_quota_is_transactional_under_threads(self):
        def reserve(_):
            try:
                self.store.reserve("concurrent", "app", 4)
                return True
            except BudgetExceeded:
                return False
        with ThreadPoolExecutor(max_workers=12) as pool:
            values = list(pool.map(reserve, range(30)))
        self.assertEqual(sum(values), 4)
        self.assertEqual(sum(x["calls"] for x in self.store.usage()), 4)

    def test_quota_snapshot(self):
        self.store.reserve("tavily", "app", 5)
        snapshot = self.store.quota_snapshot("tavily")
        self.assertEqual(snapshot["used_today"], 1)
        self.assertEqual(snapshot["used_this_month"], 0)

    def test_monthly_budget(self):
        self.store.reserve("monthly", "t", 100, 1)
        with self.assertRaises(BudgetExceeded):
            self.store.reserve("monthly", "t", 100, 1)

    def test_results_not_local_urls(self):
        from aicore.search import _hits
        r = _hits("tavily", [{"url": "http://127.0.0.1/secret"},
                            {"url": "file:///etc/passwd"},
                            {"url": "https://example.org/"}])
        self.assertEqual(len(r), 1)

    def test_deep_deduplicates_across_providers(self):
        fake = FakeTransport()
        result = SearchRouter(self.cfg, self.store, fake).search({"query": "deep", "mode": "deep"})
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(len(result["hits"]), 1)

    def test_max_attempts_separates_cached_results(self):
        fake = FakeTransport()
        router = SearchRouter(self.cfg, self.store, fake)
        one = router.search({"query": "attempts", "mode": "deep", "max_attempts": 1})
        two = router.search({"query": "attempts", "mode": "deep", "max_attempts": 2})
        one_again = router.search({"query": "attempts", "mode": "deep", "max_attempts": 1})
        self.assertEqual(one["attempts"], 1)
        self.assertEqual(two["attempts"], 2)
        self.assertEqual(two["providers"], ["tavily", "firecrawl"])
        self.assertTrue(one_again["cached"])
        self.assertEqual(len(fake.calls), 3)

    def test_identical_concurrent_searches_share_one_upstream_attempt(self):
        class BlockingTransport:
            def __init__(self):
                self.calls = 0
                self.lock = threading.Lock()
                self.entered = threading.Event()
                self.release = threading.Event()

            def request_json(self, method, url, **kwargs):
                with self.lock:
                    self.calls += 1
                self.entered.set()
                if not self.release.wait(3):
                    raise AssertionError("mock release timed out")
                return {"results": [{"url": "https://example.com/shared", "title": "Shared"}]}

        fake = BlockingTransport()
        router = SearchRouter(self.cfg, self.store, fake)
        barrier = threading.Barrier(7)

        def search(_):
            barrier.wait(timeout=3)
            return router.search({"query": "same concurrent query"})

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(search, index) for index in range(6)]
            barrier.wait(timeout=3)
            self.assertTrue(fake.entered.wait(2))
            fake.release.set()
            results = [future.result(timeout=4) for future in futures]
        self.assertEqual(fake.calls, 1)
        self.assertEqual(self.store.quota_snapshot("tavily")["used_today"], 1)
        self.assertEqual(sum(result["attempts"] == 1 for result in results), 1)
        self.assertEqual(sum(result["cached"] for result in results), 5)

    def test_distinct_queries_run_in_parallel_with_bounded_provider_concurrency(self):
        class ConcurrentTransport:
            def __init__(self):
                self.lock = threading.Lock()
                self.active = 0
                self.maximum = 0
                self.four_active = threading.Event()
                self.release = threading.Event()

            def request_json(self, method, url, **kwargs):
                with self.lock:
                    self.active += 1
                    self.maximum = max(self.maximum, self.active)
                    if self.active == 4:
                        self.four_active.set()
                if not self.release.wait(3):
                    raise AssertionError("mock release timed out")
                query = kwargs["body"]["query"].replace(" ", "-")
                with self.lock:
                    self.active -= 1
                return {"results": [{"url": "https://example.com/" + query}]}

        fake = ConcurrentTransport()
        cfg = replace(self.cfg, search_enabled=("tavily",),
                      search_daily_limits={"tavily": 20})
        router = SearchRouter(cfg, self.store, fake, max_concurrency=4)
        barrier = threading.Barrier(9)

        def search(index):
            barrier.wait(timeout=3)
            return router.search({"query": "query " + str(index)})

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(search, index) for index in range(8)]
            barrier.wait(timeout=3)
            self.assertTrue(fake.four_active.wait(2))
            fake.release.set()
            results = [future.result(timeout=4) for future in futures]
        self.assertEqual(len(results), 8)
        self.assertEqual(fake.maximum, 4)

    def test_transient_provider_errors_enter_cooldown(self):
        fake = FakeTransport({"tavily": UpstreamError(503)})
        cfg = replace(self.cfg, search_enabled=("tavily",))
        router = SearchRouter(cfg, self.store, fake)
        result = router.search({"query": "temporarily down"})
        self.assertEqual(result["failures"][0]["reason"], "http_503")
        self.assertGreater(self.store.cooldown("tavily"), 0)
        with self.assertRaises(ProviderUnavailable):
            router.search({"query": "different while down"})
        self.assertEqual(len(fake.calls), 1)

        network_store = Store()
        network_fake = FakeTransport({"tavily": ProviderUnavailable("mock connection failure")})
        try:
            network_router = SearchRouter(cfg, network_store, network_fake)
            result = network_router.search({"query": "offline connection"})
            self.assertEqual(result["failures"][0]["reason"], "provider_unavailable")
            self.assertGreater(network_store.cooldown("tavily"), 0)
            with self.assertRaises(ProviderUnavailable):
                network_router.search({"query": "offline connection retry"})
            self.assertEqual(len(network_fake.calls), 1)
        finally:
            network_store.close()


if __name__ == "__main__":
    unittest.main()
