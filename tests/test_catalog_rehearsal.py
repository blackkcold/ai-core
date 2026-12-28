"""Offline fixture publication, including the boundary between mirror and host."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aicore.catalog_snapshot import SignedCatalog, sign_snapshot
from aicore.price_candidates import catalog
from aicore.store import Store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import catalog_rehearsal as publisher
from catalog_reader import LocalMirror, URL
sys.path.pop(0)

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None


@unittest.skipUnless(Ed25519PrivateKey, "requires signed-catalog")
class Rehearsal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / "run"
        row = next(r for r in catalog()["rows"] if r["provider"] != "openrouter")
        self.args = (date.fromisoformat(row["checked"]), row["provider"], row["model"])
        self.review = publisher.preview(*self.args)
        self.approval = publisher.digest(self.review)
        self.now = 1800000000
        self.mirror = LocalMirror(self.target / "public" / "models.json")
        self.stack = self.enterContext(ExitStack())

    def reader(self, pin):
        db = self.stack.enter_context(closing(Store(self.root / "reader.db", clock=lambda: self.now)))
        return SignedCatalog(db, url=URL, channel="rehearsal", public_key=pin, transport=self.mirror)

    def test_review_boundary(self):
        day, provider, model = self.args
        self.assertEqual(self.approval, publisher.digest(publisher.preview(*self.args)))
        self.assertIsNone(self.review["effective"])
        self.assertEqual(self.review["snapshot"]["models"], [
            {"provider": provider, "id": model, "features": []}])
        for args in [(day - timedelta(days=1), provider, model),
                     (day + timedelta(days=30), provider, model),
                     (day, "openrouter", "openrouter/auto"), (day, provider, "unknown-example")]:
            with self.assertRaises(ValueError):
                publisher.preview(*args)
        with patch.object(Ed25519PrivateKey, "generate", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                publisher.stage(self.target, day + timedelta(days=1), provider, model, self.approval)
        self.assertFalse(self.target.exists())

    def test_staging_and_pinned_readers(self):
        publisher.stage(self.target, *self.args, self.approval)
        with self.assertRaises(FileExistsError):
            publisher.stage(self.target, *self.args, self.approval)
        self.assertEqual([p.name for p in self.mirror.path.parent.iterdir()], ["models.json"])
        self.assertEqual(set(json.loads(self.mirror.path.read_bytes())), {"payload", "signature"})
        pin = (self.target / "host/test.pub").read_bytes()
        readers = [self.reader(pin) for _ in range(4)]
        self.assertTrue(all(c.read()["revision"] == 0 for c in readers))
        self.assertEqual(self.mirror.calls, 0)
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(SignedCatalog.refresh, readers))
        self.assertEqual(sum(r["requests"] for r in results), 1)
        self.assertEqual(self.mirror.calls, 1)
        self.assertTrue(all(c.read()["models"] == self.review["snapshot"]["models"] for c in readers))
        self.now += 86400
        other = Ed25519PrivateKey.generate()
        self.mirror.path.write_bytes(publisher.canonical(sign_snapshot(self.review["snapshot"], other)))
        result = self.reader(pin).refresh()
        self.assertEqual((result["source"], result["status"], result["local_age"]),
                         ("last_verified", "refresh_rejected", "stale"))
        self.assertIsNone(result["signature_expires_at"])
        self.assertFalse(result["account_entitlement_verified"])

    def test_corrective_revision(self):
        # A separate test-only key exercises operator recovery within one pin.
        key = Ed25519PrivateKey.generate()
        reader = self.reader(key.public_key().public_bytes_raw())
        self.mirror.path.parent.mkdir(parents=True)
        one = self.review["snapshot"]
        for snapshot, outcome, revision in (
            (one, "updated", 1),
            (dict(one, models=[], revision=2), "updated", 2),
            (one, "revision_rejected", 2),
            (dict(one, revision=2), "revision_rejected", 2),
            (dict(one, revision=3), "updated", 3),
        ):
            self.now += 86400
            self.mirror.path.write_bytes(publisher.canonical(sign_snapshot(snapshot, key)))
            result = reader.refresh()
            self.assertEqual((result["status"], result["revision"]), (outcome, revision))
        self.assertEqual(reader.read()["models"], one["models"])
