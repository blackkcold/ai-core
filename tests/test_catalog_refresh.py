"""No external requests. Real processes and HTTP on loopback below the pinned transport."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import hashlib
import io
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import OpenerDirector, Request

from aicore.catalog_snapshot import CatalogError, SignedCatalog, sign_snapshot
from aicore.store import Store
from aicore.transport import Transport

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None

URL = "https://catalog.example.invalid/models"
DATE = "Sun, 06 Nov 1994 08:49:37 GMT"
START = 1800000000


def signed(key, revision):
    return sign_snapshot({"schema_version": 1, "revision": revision,
                          "channel": "stable", "models": []}, key)


def response(data, **headers):
    stream = io.BytesIO(json.dumps(data).encode())
    stream.headers = headers
    return stream


def worker(db, port, key, now, barrier, crash):
    original = OpenerDirector.open

    def loopback(self, req, **kw):
        if req.full_url != URL or req.get_method() != "GET" or req.has_header("Authorization"):
            raise AssertionError("unexpected request")
        local = Request(f"http://127.0.0.1:{port}/fixture", headers=dict(req.header_items()))
        result = original(self, local, **kw)
        if crash:
            os._exit(23)  # Lose the response after spending the slot.
        return result

    store = Store(db, clock=lambda: now)
    catalog = SignedCatalog(store, url=URL, public_key=key, ttl_seconds=60,
                            transport=Transport(use_proxy=False))
    with patch.object(OpenerDirector, "open", loopback):
        if barrier:
            barrier.wait(30)
        catalog.refresh()
    store.close()


@unittest.skipUnless(Ed25519PrivateKey, "requires signed-catalog")
class CatalogRefresh(unittest.TestCase):
    def setUp(self):
        self.now = START
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name, "catalog.db"))
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes_raw()
        self.db = Store(self.path, clock=lambda: self.now)
        self.addCleanup(self.db.close)
        self.transport = Transport(use_proxy=False)
        self.catalog = SignedCatalog(self.db, url=URL, public_key=self.public,
                                     transport=self.transport, ttl_seconds=60)

    def test_public_stable_artifact(self):
        root = Path(__file__).resolve().parents[1] / "catalog" / "stable"
        manifest = json.loads((root / "manifest.json").read_bytes())
        wire = (root / "models.json").read_bytes()
        envelope = json.loads(wire)
        pin = base64.b64decode(manifest["public_key_base64"], validate=True)
        fingerprint = "a50345f2e0b6c6636a85385469284f1767871a1ba49f7cfe928654a937519850"
        self.assertEqual(hashlib.sha256(pin).hexdigest(), fingerprint)
        self.assertEqual(manifest["public_key_sha256"], fingerprint)
        self.assertEqual(manifest["key_id"], "aicore-stable-" + fingerprint[:16])
        self.assertEqual(manifest["algorithm"], "Ed25519")
        self.assertEqual(manifest["url"], "https://raw.githubusercontent.com/blackkcold/ai-core/main/catalog/stable/models.json")
        self.assertEqual(hashlib.sha256(wire).hexdigest(), manifest["envelope_sha256"])
        payload = base64.b64decode(envelope["payload"], validate=True)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), manifest["payload_sha256"])
        reader = SignedCatalog(self.db, url=manifest["url"], public_key=pin,
                               transport=self.transport)
        with patch.object(OpenerDirector, "open", side_effect=lambda *a, **kw: response(envelope)):
            self.assertEqual(reader.refresh()["status"], "updated")
            self.assertEqual(self.catalog.refresh()["status"], "refresh_rejected")
        view = reader.read()
        self.assertEqual(view["source"], "last_verified")
        self.assertTrue(view["advisory_only"])
        self.assertFalse(view["account_entitlement_verified"])
        for field in ("channel", "revision", "schema_version"):
            self.assertEqual(view[field], manifest[field])
        self.assertGreaterEqual(view["revision"], 1)
        self.assertTrue(view["models"])
        self.assertFalse(any(row["features"] for row in view["models"]))
        self.now += 86400
        self.assertEqual(reader.read()["local_age"], "stale")

    def test_processes_conditional_and_crash(self):
        attempts = []
        body = json.dumps(signed(self.key, 1)).encode()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                tag = self.headers.get("If-None-Match")
                attempts.append((tag, self.headers.get("If-Modified-Since")))
                self.send_response(304 if tag else 200)
                self.send_header("ETag", '"first"')
                self.send_header("Last-Modified", DATE)
                self.end_headers()
                if not tag:
                    self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        ctx = multiprocessing.get_context("spawn")

        def batch(crash=False):
            barrier = None if crash else ctx.Barrier(4)
            args = (self.path, server.server_port, self.public, self.now, barrier, crash)
            children = [ctx.Process(target=worker, args=args) for _ in range(1 if crash else 4)]
            try:
                for child in children:
                    child.start()
                for child in children:
                    child.join(45)
                    self.assertEqual(child.exitcode, 23 if crash else 0)
            finally:
                for child in children:
                    if child.is_alive():
                        child.terminate()
                        child.join()

        for _ in range(4):
            self.assertEqual(self.catalog.read()["requests"], 0)
        self.assertEqual(attempts, [])
        batch(crash=True)
        self.assertEqual(self.catalog.read()["last_refresh"], "pending")
        self.now += 59
        batch()
        self.assertEqual(len(attempts), 1)
        self.now += 1
        batch()
        self.assertEqual(self.catalog.read()["revision"], 1)
        self.assertEqual(attempts, [(None, None)] * 2)
        self.now += 86400
        batch()
        self.assertEqual(attempts, [(None, None)] * 2 + [('"first"', DATE)])
        r = self.catalog.read()
        self.assertEqual((r["last_refresh"], r["checked_at"], r["first_seen_at"]),
                         ("not_modified", self.now, START + 60))
        self.assertEqual(r["local_age"], "stale")
        self.assertIsNone(r["signature_expires_at"])
        self.assertFalse(r["account_entitlement_verified"])
        print("Signed catalog: 4 readers, 0 offline GETs, 1 crash GET, 0 early retries,"
              " 1 recovery GET, 1 conditional GET", flush=True)

    def test_independent_scopes_and_late_owner(self):
        entered, release = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            self.assertFalse(self.db.db.in_transaction)
            entered.set()
            release.wait(10)
            return response(signed(self.key, 1))

        with patch.object(self.transport, "open", slow), ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.catalog.refresh)
            try:
                self.assertTrue(entered.wait(5))
                other = Transport(use_proxy=False)
                same = SignedCatalog(self.db, url=URL, public_key=self.public,
                                     ttl_seconds=60, transport=other)
                different = SignedCatalog(self.db, url=URL + "-2", public_key=self.public, transport=other)
                with patch.object(other, "open", side_effect=[response(signed(self.key, 7)),
                                                              response(signed(self.key, 2))]) as send:
                    self.assertEqual(same.refresh()["requests"], 0)
                    self.assertEqual(different.refresh()["revision"], 7)
                    self.assertEqual(same.read()["revision"], 0)
                    self.now += 60
                    self.assertEqual(same.refresh()["revision"], 2)
                    self.assertEqual(send.call_count, 2)
            finally:
                release.set()
            self.assertEqual(first.result()["status"], "superseded")
            self.assertEqual(self.catalog.read()["revision"], 2)

    def test_old_row_and_key_isolation(self):
        with patch.object(self.transport, "open", side_effect=[
                response(signed(self.key, 1), ETag='"old"'), response(signed(self.key, 1)),
                response(signed(self.key, 1)), response(signed(self.key, 1))]) as send:
            self.catalog.refresh()
            # Simulate a v1.17 cache without any unsigned scheduling metadata.
            self.db.db.execute("DELETE FROM catalog_refresh")
            old = self.catalog.read()
            self.assertEqual((old["revision"], old["local_age"], old["checked_at"]), (1, "unknown", None))
            self.assertEqual(self.catalog.refresh()["local_age"], "unknown")
            for key, channel in ((self.public, "beta"),
                                 (Ed25519PrivateKey.generate().public_key().public_bytes_raw(), "stable")):
                other = SignedCatalog(self.db, url=URL, public_key=key, channel=channel,
                                      transport=self.transport)
                r = other.refresh()
                self.assertEqual((r["source"], r["status"]), ("bundled", "refresh_rejected"))
                self.assertFalse(send.call_args.kwargs.get("headers"))
            self.assertEqual(self.catalog.read()["revision"], 1)
            self.assertEqual(send.call_count, 4)

    def test_invalid_backoff_and_recovery(self):
        for ttl in (True, 59, 86401, 120.0):
            with self.assertRaises(CatalogError):
                SignedCatalog(self.db, url=URL, public_key=self.public, ttl_seconds=ttl)
        bad = signed(Ed25519PrivateKey.generate(), 2)
        limited = HTTPError(URL, 429, "slow", {"Retry-After": "90001"}, io.BytesIO())
        with patch.object(self.transport._opener, "open", side_effect=[
                response(signed(self.key, 1), ETag='"safe"'), response(bad, ETag='"bad"'),
                TimeoutError(), limited, response(signed(self.key, 3))]) as send:
            self.assertEqual(self.catalog.refresh()["local_age"], "recent")
            self.now += 60
            for delay in (60, 120, 90001):
                r = self.catalog.refresh()
                self.assertEqual((r["status"], r["revision"], r["requests"]), ("refresh_rejected", 1, 1))
                self.assertEqual(r["next_refresh_at"], self.now + delay)
                self.assertEqual(send.call_args.args[0].get_header("If-none-match"), '"safe"')
                self.now += delay - 1
                self.assertEqual(self.catalog.refresh()["requests"], 0)
                self.now += 1
            self.assertEqual(self.catalog.read()["local_age"], "stale")
            self.assertEqual(self.catalog.refresh()["revision"], 3)
            self.assertEqual(send.call_count, 5)
            self.now -= 1
            self.assertEqual(self.catalog.read()["local_age"], "unknown")

    def test_unsolicited_304_and_damaged_cache(self):
        def unchanged():
            return HTTPError(URL, 304, "same", {}, io.BytesIO())

        with patch.object(self.transport._opener, "open", side_effect=[
                unchanged(), response(signed(self.key, 1), ETag='"tag"\r\nX: bad'),
                unchanged(), response(signed(self.key, 1), ETag='"good"'), unchanged()]) as send:
            for expected in ("refresh_rejected", "updated", "refresh_rejected", "unchanged"):
                self.assertEqual(self.catalog.refresh()["status"], expected)
                self.assertFalse(send.call_args.args[0].has_header("If-none-match"))
                self.now += 60
            self.db.db.execute("UPDATE signed_catalog SET envelope='{}'")
            self.assertEqual(self.catalog.read()["status"], "cache_invalid")
            r = self.catalog.refresh()
            self.assertFalse(send.call_args.args[0].has_header("If-none-match"))
            self.assertEqual((r["source"], r["status"]), ("bundled", "refresh_rejected"))


if __name__ == "__main__":
    if Ed25519PrivateKey is None:
        raise SystemExit("install signed-catalog before running this check")
    unittest.main()
