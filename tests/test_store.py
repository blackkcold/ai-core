import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aicore.store import Store


class StoreTests(unittest.TestCase):
    def test_service_preserves_memory_and_durable_paths(self):
        from aicore import Settings
        from aicore.service import Service

        memory = Service(Settings(state_db=":memory:"))
        try:
            self.assertEqual(memory.store.path, ":memory:")
            self.assertEqual(memory.store.db.execute("PRAGMA database_list").fetchone()[2], "")
        finally:
            memory.store.close()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Settings(state_db=str(Path(tmp) / "nested" / "ledger.db"))
            first = Service(cfg)
            try:
                first.store.reserve("wikipedia", "test", 1)
            finally:
                first.store.close()
            second = Service(cfg)
            try:
                self.assertEqual(second.store.path, str(cfg.resolved_db))
                self.assertEqual(second.store.quota_snapshot("wikipedia")["used_today"], 1)
            finally:
                second.store.close()

    def test_tilde_path_is_normalized_for_directory_and_connection(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"HOME": home}):
                expected = os.path.join(home, "nested", "state.sqlite3")
                store = Store("~/nested/state.sqlite3")
                try:
                    self.assertEqual(store.path, str(Path(expected).resolve()))
                    store.cache_put("local", {"ok": True}, 60)
                    self.assertEqual(store.cache_get("local"), {"ok": True})
                    self.assertTrue(os.path.isfile(expected))
                finally:
                    store.close()

    def test_expired_cache_cleanup_is_bounded_and_preserves_usage_history(self):
        now = [1_000]
        store = Store(clock=lambda: now[0])
        try:
            store.reserve("tavily", "tenant", 5)
            for index in range(140):
                store.cache_put("expired-" + str(index), {"index": index}, 1)
            now[0] += 2
            store.cache_put("live", {"live": True}, 60)
            expired = store.db.execute(
                "SELECT COUNT(*) AS count FROM cache WHERE expires<=?", (now[0],)
            ).fetchone()["count"]
            self.assertEqual(expired, 12)
            self.assertIsNone(store.cache_get("expired-0"))
            self.assertEqual(store.cache_get("live"), {"live": True})
            self.assertEqual(store.quota_snapshot("tavily")["used_today"], 1)
            self.assertEqual(store.usage("tenant")[0]["calls"], 1)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
