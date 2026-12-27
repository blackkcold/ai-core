from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import io
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from aicore import capsule
from aicore.errors import InvalidRequest, UpstreamError
from aicore.search_evidence import evidence_id
from aicore.settings import Settings
from aicore.store import Store
from aicore.transport import Transport


def wire(data):
    stream = io.BytesIO(json.dumps(data).encode())
    stream.headers = {}
    return stream


def answer(*args, **kwargs):
    row = {"pageid": 17, "title": "Fixture", "snippet": "synthetic-secret"}
    return wire({"query": {"search": [row, row, dict(row, pageid=23)]}})


class PublicQuery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "state.db")
        self.now = 1800000000
        self.db = Store(self.path, clock=lambda: self.now)
        self.addCleanup(self.db.close)
        self.recipe = capsule.search_example()
        mock = patch.object(Transport, "open", side_effect=answer)
        self.send = mock.start()
        self.addCleanup(mock.stop)

    def call(self, job="op", **changes):
        options = dict(store=self.db, project="A", request_id=job, allow_wikipedia=True,
                       daily_limit=4, settings=Settings(search_monthly_limits={"wikipedia": 20}))
        return capsule.search(self.recipe, "public-test &lang=zh", **{**options, **changes})

    def test_offline_and_closed(self):
        plan = capsule.plan(self.recipe)
        self.assertEqual((plan["requests"], plan["availability"]), (0, "unknown"))
        for key, value in [("language", "zh"), ("url", "http://other"), ("limit", True),
                           ("provider", "auto"), ("key", "X"), ("privacy", "loopback"),
                           ("capability", "chat.private"), ("budget", "local-chat-v1")]:
            with self.assertRaises(InvalidRequest):
                capsule.plan({**self.recipe, key: value})
        with self.assertRaises(InvalidRequest):
            capsule.invoke(self.recipe, "private", budget=None, request_id="x")
        with self.assertRaises(InvalidRequest):
            capsule.search(capsule.example("x:latest"), "private", store=self.db, project="A", request_id="x")
        for changes in ({"allow_wikipedia": 1}, {"daily_limit": 0}, {"daily_limit": True},
                        {"settings": Settings(search_enabled=())}, {"cache_seconds": -1}):
            with self.assertRaises(InvalidRequest):
                self.call(**changes)
        with self.assertRaises(InvalidRequest):
            capsule.search(self.recipe, "x", store=self.db, project="A", request_id="x")
        self.assertFalse(self.db.usage())
        self.send.assert_not_called()

    def test_dispatch_and_evidence(self):
        value = self.call(settings=Settings(search_allow_metered=True))
        receipt, output = value["receipt"], value["output"]
        self.assertEqual((receipt["attempts"], receipt["requests"], receipt["status"]), (1, 1, "completed"))
        self.assertIsNone(receipt["price"])
        self.assertEqual(receipt["evidence_ids"], [evidence_id(x) for x in output["hits"]])
        self.assertEqual([x["rank"] for x in output["hits"]], [1, 3])
        self.assertEqual([x["rank"] for x in output["hits"][0]["sources"]], [1, 2])
        self.assertEqual(output["providers"], ["wikipedia"])
        method, url = self.send.call_args.args
        self.assertEqual((method, url.split("?")[0]), ("GET", "https://en.wikipedia.org/w/api.php"))
        self.assertEqual(parse_qs(urlsplit(url).query)["srsearch"], ["public-test &lang=zh"])
        self.assertIsNone(self.send.call_args.kwargs["headers"])
        self.assertEqual(self.call()["receipt"]["status"], "duplicate")
        self.assertEqual(self.send.call_count, 1)
        for hidden in ("public-test", "synthetic-secret"):
            self.assertNotIn(hidden, str(receipt) + str(list(self.db.db.iterdump())))
        self.assertEqual(self.db.llm_usage(), [])

    def test_invalid_query_and_misrouted_adapter(self):
        bad = capsule.search(self.recipe, "", store=self.db, project="A", request_id="bad",
                             allow_wikipedia=True, daily_limit=1, settings=Settings())
        self.assertEqual(bad["receipt"]["status"], "rejected")

        def wrong(provider, query, key, transport, timeout):
            transport.request_json("GET", "https://en.wikipedia.org.other.invalid/w/api.php?q=x",
                                   timeout=timeout)
        with patch("aicore.search._call", side_effect=wrong):
            r = self.call()["receipt"]
            self.assertEqual((r["status"], r["requests"], r["reserved_units"]), ("upstream_error", 0, 1))
        self.send.assert_not_called()

    def test_bad_cached_attribution_stays_offline(self):
        self.call(cache_seconds=10)
        key, = self.db.db.execute("SELECT key FROM cache").fetchone()
        data = self.db.cache_get(key)
        self.assertIsNone(data["query"])
        data["hits"][0]["sources"][0]["url"] = "https://other.invalid"
        self.db.cache_put(key, data, 10)
        result = self.call("read", cache_seconds=10)
        self.assertEqual(result["receipt"]["status"], "failed")
        self.assertIsNone(result["output"])
        self.assertEqual(self.send.call_count, 1)

    def test_cache_ttl_tenant_and_limits(self):
        a = self.call(cache_seconds=5)
        b = self.call("next", cache_seconds=5)
        self.assertEqual(a["output"], b["output"])
        self.assertEqual((b["receipt"]["requests"], b["receipt"]["cached"]), (0, True))
        self.call(project="B", cache_seconds=5)
        self.now += 6
        self.call("expired", cache_seconds=5)
        self.assertEqual(self.send.call_count, 3)
        for settings in (Settings(search_daily_limits={"wikipedia": 3}),
                         Settings(search_monthly_limits={"wikipedia": 2})):
            r = self.call("cap", settings=settings)["receipt"]
            self.assertEqual((r["status"], r["requests"]), ("budget_exceeded", 0))
        self.assertEqual(self.send.call_count, 3)

    def test_concurrent_attempt_and_shared_limit(self):
        def submit(job):
            with closing(Store(self.path)) as store:
                return self.call(job, store=store, daily_limit=2)["receipt"]["status"]
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(submit, ["same"] * 5))
            self.assertEqual(results.count("duplicate"), 4)
            results = list(pool.map(submit, [f"id{i}" for i in range(6)]))
            self.assertEqual(results.count("budget_exceeded"), 5)
        self.assertEqual(self.send.call_count, 2)

    def test_cancellation_before_and_after_dispatch(self):
        flag = Event()
        flag.set()
        first = self.call(cancel=flag)["receipt"]
        self.assertEqual((first["status"], first["requests"], first["reserved_units"]), ("cancelled", 0, 0))
        flag.clear()

        def late(*args, **kwargs):
            flag.set()
            return answer()
        self.send.side_effect = late
        after = self.call(cancel=flag)
        self.assertEqual(after["receipt"]["status"], "cancelled")
        self.assertEqual(after["receipt"]["reserved_units"], 1)
        self.assertIsNone(after["output"])
        self.assertEqual(self.call()["receipt"]["status"], "duplicate")
        self.assertEqual(self.send.call_count, 1)

    def test_store_error_after_commit_is_not_free_or_replayed(self):
        reserve = self.db.reserve

        def interrupt(*args, **kwargs):
            reserve(*args, **kwargs)
            raise KeyboardInterrupt()
        with patch.object(self.db, "reserve", side_effect=interrupt):
            r = self.call()["receipt"]
            self.assertEqual((r["status"], r["budget_state"], r["requests"]), ("cancelled", "unknown", 0))
            self.assertIsNone(r["attempts"])
        self.assertEqual(self.call()["receipt"]["status"], "duplicate")
        self.send.assert_not_called()

    def test_deadline_after_dispatch(self):
        now = [100.0]

        def late(*args, **kwargs):
            now[0] += 30
            return answer()
        self.send.side_effect = late
        with patch("aicore.search.time.monotonic", side_effect=lambda: now[0]):
            result = self.call()
        self.assertEqual(result["receipt"]["status"], "deadline")
        self.assertEqual(result["receipt"]["requests"], 1)
        self.assertIsNone(result["output"])

    def test_empty_unknown_and_cooldown(self):
        self.send.side_effect = [wire({"query": {"search": []}}), wire({"error": {"info": "secret"}}),
                                 UpstreamError(429)]
        self.assertEqual(self.call()["output"]["hits"], [])
        bad = self.call("bad")
        self.assertEqual(bad["receipt"]["status"], "upstream_error")
        self.assertNotIn("secret", str(bad))
        self.assertIsNone(bad["output"])
        self.assertEqual(self.call("blocked")["receipt"]["requests"], 0)
        self.now += 31
        self.assertEqual(self.call("rate")["receipt"]["requests"], 1)
        self.assertEqual(self.call("cool")["receipt"]["requests"], 0)
        self.assertEqual(self.send.call_count, 3)
