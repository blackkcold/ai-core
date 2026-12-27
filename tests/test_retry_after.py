"""Exercise actual HTTPError translation and search admission without a socket."""
import io
import tempfile
import unittest
from email.utils import formatdate
from unittest.mock import patch
from urllib.error import HTTPError

from aicore import capsule
from aicore.settings import Settings
from aicore.store import Store
from aicore.transport import _retry_after


class SearchCooldownTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1800000000
        clock = patch("time.time", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.path = tmp.name + "/state.db"

    def invoke(self, db, project, job):
        return capsule.search(capsule.search_example(), "public " + job, store=db, project=project,
                              request_id=job, daily_limit=5, allow_wikipedia=True,
                              settings=Settings())["receipt"]

    def db(self):
        store = Store(self.path)
        self.addCleanup(store.close)
        return store

    def cycle(self, value, seconds):
        a, b = self.db(), self.db()
        headers = {} if value is None else {"Retry-After": value}
        error = HTTPError("fixture", 429, "slow", headers, io.BytesIO())
        success = io.BytesIO(b'{"query":{"search":[{"pageid":42,"title":"Example","snippet":"text"}]}}')
        success.headers = {}
        with patch("urllib.request.OpenerDirector.open", side_effect=[error, success]) as send:
            self.assertEqual(self.invoke(a, "first", "one")["status"], "upstream_error")
            self.assertEqual(b.cooldown("wikipedia"), seconds)
            self.now = int(self.now) + 2
            b.set_cooldown("wikipedia", 5)
            self.assertEqual(a.cooldown("wikipedia"), seconds - 2)
            self.now += seconds - 2.25
            totals = list(map(tuple, a.db.execute("SELECT * FROM quotas")))
            for project in ("first", "second"):
                receipt = self.invoke(b, project, "new")
                self.assertEqual((receipt["requests"], receipt["reserved_units"]), (0, 0))
            self.assertEqual(list(map(tuple, b.db.execute("SELECT * FROM quotas"))), totals)
            self.assertEqual(sum(r["calls"] for r in b.usage()), 1)
            self.assertEqual(send.call_count, 1)
            self.now += .25
            self.assertEqual(self.invoke(b, "second", "new")["status"], "completed")
            self.assertEqual([c.args[0].get_method() for c in send.call_args_list], ["GET", "GET"])
            self.assertEqual(sum(r["calls"] for r in a.usage()), 2)

    def test_date(self):
        self.now += .75
        self.cycle(formatdate(int(self.now) + 90001, usegmt=True), 90001)

    def test_seconds(self):
        self.cycle(" 0007200\t", 7200)

    def test_long_seconds_rounded_up(self):
        self.now += .25
        self.cycle("90001", 90002)

    def test_defensive_fallback(self):
        for i, header in enumerate((None, "0", "-7", "1.5", "²", "bad", formatdate(0, usegmt=True))):
            with self.subTest(header=header):
                self.path += str(i)
                self.cycle(header, 60)

    def test_obsolete_dates_and_invalid_suffix(self):
        self.now = 780000000
        for value in ("Sunday, 06-Nov-94 08:49:37 GMT", "Sun Nov  6 08:49:37 1994"):
            self.assertEqual(_retry_after(value), (4111777, 784111777))
            self.assertEqual(_retry_after(value + " extra"), (None, None))

    def test_overflow_holds(self):
        db = self.db()
        error = HTTPError("fixture", 429, "slow", {"Retry-After": "9" * 5000}, io.BytesIO())
        with patch("urllib.request.OpenerDirector.open", side_effect=error) as send:
            self.invoke(db, "first", "one")
            self.assertEqual(db.cooldown("wikipedia") + self.now, 2**63 - 1)
            self.now += 10**8
            self.assertEqual(self.invoke(db, "second", "two")["attempts"], 0)
            self.assertEqual(send.call_count, 1)

    def test_cooldown_between_preflight_and_reservation(self):
        a, b = self.db(), self.db()
        reserve = a.reserve

        def race(*args, **kwargs):
            b.set_cooldown("wikipedia", 120)
            return reserve(*args, **kwargs)

        with patch.object(a, "reserve", race), patch("urllib.request.OpenerDirector.open") as send:
            result = self.invoke(a, "first", "job")
            self.assertEqual((result["status"], result["reserved_units"]), ("unavailable", 0))
            send.assert_not_called()
            self.assertEqual(a.usage(), [])
            self.assertEqual(b.quota_snapshot("wikipedia")["used_today"], 0)
