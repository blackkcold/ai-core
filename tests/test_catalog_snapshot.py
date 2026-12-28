import base64
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aicore.catalog_snapshot import CatalogError, SignedCatalog, _verify, sign_snapshot
from aicore.errors import ProviderUnavailable
from aicore.registry import get_provider
from aicore.store import Store

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None


URL = "https://catalog.example.org/models.v1.json"
BASE = "https://api.commandcode.ai/provider/v1"


class Fixture:
    def __init__(self):
        self.calls = []
        self.envelope = None

    def request_json(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.envelope is None:
            raise ProviderUnavailable("fixture offline")
        return self.envelope


def payload(revision=1, ident="deepseek/deepseek-v4-flash", channel="stable"):
    return {"schema_version": 1, "channel": channel, "revision": revision,
            "models": [{"provider": "command-code", "id": ident, "features": ["text"]}]}


@unittest.skipUnless(Ed25519PrivateKey, "install the signed-catalog extra for offline signature tests")
class TestCatalogSnapshot(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes_raw()
        self.now = 1800000000
        self.store = Store(clock=lambda: self.now)
        self.addCleanup(self.store.close)
        self.transport = Fixture()
        self.catalog = SignedCatalog(self.store, url=URL, public_key=self.public,
                                     transport=self.transport)

    def test_opt_in_and_metadata_only(self):
        self.assertEqual(self.catalog.read()["source"], "bundled")
        self.assertEqual(self.transport.calls, [])
        self.transport.envelope = sign_snapshot(payload(), self.key)
        response = self.catalog.refresh()
        self.assertEqual((response["source"], response["revision"], response["status"]),
                         ("last_verified", 1, "updated"))
        self.assertTrue(response["advisory_only"])
        self.assertFalse(response["account_entitlement_verified"])
        self.assertEqual(self.transport.calls, [("GET", URL, {"timeout": 10, "max_bytes": 512_000})])
        self.assertEqual(get_provider("command-code").base_url, BASE)
        self.now += 3600
        self.assertEqual(self.catalog.refresh()["status"], "unchanged")

    def test_network_signature_schema_and_channel_failures_keep_last_good(self):
        self.transport.envelope = sign_snapshot(payload(2), self.key)
        self.assertEqual(self.catalog.refresh()["revision"], 2)
        original = self.transport.envelope
        forged = {**original, "payload": base64.b64encode(json.dumps(payload(3)).encode()).decode()}
        bad_revision = payload(3)
        bad_revision.update(schema_version=2)
        hostile = payload(3)
        hostile["models"][0]["base_url"] = "https://wrong.example"
        for candidate in (None, forged, sign_snapshot(payload(3), Ed25519PrivateKey.generate()),
                          sign_snapshot(payload(3, channel="preview"), self.key), {"payload": ""},
                          self._raw_signed(bad_revision), self._raw_signed(hostile),
                          self._raw_signed(b'{"schema_version":1,"schema_version":1}')):
            with self.subTest(candidate=candidate):
                self.now += 86400
                self.transport.envelope = candidate
                result = self.catalog.refresh()
                self.assertEqual((result["revision"], result["status"]), (2, "refresh_rejected"))

    def _raw_signed(self, data):
        # Bypass the trusted publisher's validation to exercise the verifier.
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        return {"payload": base64.b64encode(raw).decode(),
                "signature": base64.b64encode(self.key.sign(b"aicore-model-catalog-v1\x00" + raw)).decode()}

    def test_signed_display_cannot_supply_execution_policy(self):
        for key, value in (("access", "trial"), ("key_env", "OTHER"), ("enabled", True),
                           ("cost", 0), ("capability", "image.generate")):
            candidate = payload(1)
            candidate["models"][0][key] = value
            self.now += 86400
            self.transport.envelope = self._raw_signed(candidate)
            self.assertEqual(self.catalog.refresh()["status"], "refresh_rejected")

    def test_offline_first_and_bad_urls(self):
        result = self.catalog.refresh()
        self.assertEqual((result["source"], result["revision"], result["status"]),
                         ("bundled", 0, "refresh_rejected"))
        for url in ("http://catalog.example.org/models", "https://user@catalog.example.org/models",
                    "https://catalog.example.org:444/models", URL + "?key=x", URL + "#x"):
            with self.assertRaises(CatalogError):
                SignedCatalog(self.store, url=url, public_key=self.public)

    def test_rollback_and_equivocation_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = str(Path(directory) / "catalog.sqlite")
            store = Store(filename, clock=lambda: self.now)
            try:
                catalog = SignedCatalog(store, url=URL, public_key=self.public, transport=self.transport)
                self.transport.envelope = sign_snapshot(payload(4), self.key)
                self.assertEqual(catalog.refresh()["status"], "updated")
            finally:
                store.close()
            second = Store(filename, clock=lambda: self.now)
            try:
                catalog = SignedCatalog(second, url=URL, public_key=self.public, transport=self.transport)
                for bad in (payload(3), payload(4, "same-revision-other-content")):
                    self.now += 86400
                    self.transport.envelope = sign_snapshot(bad, self.key)
                    self.assertEqual(catalog.refresh()["status"], "revision_rejected")
                    self.assertEqual(catalog.read()["models"], payload(4)["models"])
                self.now += 86400
                self.transport.envelope = sign_snapshot(payload(5, "restored-old-model"), self.key)
                self.assertEqual(catalog.refresh()["status"], "updated")
                self.assertEqual(catalog.read()["revision"], 5)
            finally:
                second.close()

    def test_parallel_accept_persists_highest_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "catalog.sqlite")
            stores = [Store(path) for _ in range(4)]
            try:
                sources = [Fixture() for _ in stores]
                for revision, source in enumerate(sources, 1):
                    source.envelope = sign_snapshot(payload(revision), self.key)
                catalogs = [SignedCatalog(store, url=URL, public_key=self.public, transport=source)
                            for store, source in zip(stores, sources)]
                # Simulate concurrent verified writers including pre-TTL installations.
                def accept(i):
                    envelope = sources[i].envelope
                    snapshot, digest = _verify(envelope, self.public, "stable")
                    return stores[i].catalog_accept(catalogs[i]._scope, snapshot["revision"],
                                                    digest, json.dumps(envelope))

                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(accept, reversed(range(4))))
                self.assertEqual([catalog.read()["revision"] for catalog in catalogs], [4] * 4)
            finally:
                for store in stores:
                    store.close()
