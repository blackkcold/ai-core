"""Access metadata and installed-adapter boundaries, without provider traffic."""
from copy import deepcopy
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from aicore import get_provider, profiles
from aicore.access import _report, _validate, access_catalog
from aicore.cli import main
from aicore.errors import InvalidRequest
from aicore.free import FREE_CLOUD, free_cloud_route
from aicore.images import ImageRequest
from aicore.registry import RegistryError

DOC = json.loads((Path(__file__).resolve().parents[1] /
                  "aicore/providers.json").read_text(encoding="utf-8"))["access_evidence"]


class AccessTests(unittest.TestCase):
    def test_schema_and_separation(self):
        _validate(DOC)
        for bad in (dict(DOC, schema_version=True), dict(DOC, schema_version=2),
                    dict(DOC, records=DOC["records"]*2), dict(DOC, auth_env="KEY")):
            with self.assertRaises(InvalidRequest):
                _validate(bad)
        for field, value in [("model", []), ("access", "free"), ("verified_at", "2026-02-30"),
                             ("sources", ["http://example.org"]), ("sources", []),
                             ("access", "zero_price_route"), ("endpoint", "https://example.org"),
                             ("enabled", True), ("auth", "none"), ("key_env", "OTHER"),
                             ("quota", dict(DOC["records"][0]["quota"], amount=True))]:
            bad = deepcopy(DOC)
            bad["records"][0][field] = value
            with self.subTest(field=field), self.assertRaises(InvalidRequest):
                _validate(bad)

    def test_clock_and_trial_are_display_only(self):
        doc = deepcopy(DOC)
        row = next(r for r in doc["records"] if r["provider"] == "openai")
        row["access"] = "trial"
        for age, status in [(-1, "future"), (0, "current"), (59, "current"), (60, "expired")]:
            day = date.fromisoformat(row["verified_at"]) + timedelta(days=age)
            report = _report(doc, day, "openai", True)["records"][0]
            self.assertEqual(report["evidence_state"], status)
            self.assertEqual(report["core_gate"], "explicit_paid_image")
            self.assertEqual(status in report["warnings"], status != "current")
            self.assertFalse(free_cloud_route("openai", row["model"]))

    def test_retired_and_reference_only(self):
        rows = access_catalog("gemini", doctor=True)["records"]
        retired = next(r for r in rows if r["model"] == "gemini-2.5-flash")
        self.assertIn("deprecated", retired["warnings"])
        self.assertEqual({r["core_gate"] for r in rows}, {"metered_chat_limit"})
        self.assertTrue(all(free_cloud_route(r["provider"], r["model"]) for r in FREE_CLOUD))
        item, = access_catalog("cloudflare-workers-ai", doctor=True)["records"]
        self.assertIn("no_adapter", item["warnings"])
        self.assertIsNone(item["credential_env"])
        with self.assertRaises(RegistryError):
            get_provider(item["provider"])
        with self.assertRaises(InvalidRequest):
            ImageRequest(item["provider"], item["model"], "synthetic")
        with self.assertRaises(InvalidRequest):
            access_catalog("unreviewed")
        self.assertEqual(access_catalog("wikipedia")["records"][0]["core_gate"], "search")

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic-secret", "AI_CORE_PORT": "invalid"})
    def test_offline_cli_and_profile(self):
        with patch("aicore.cli.Service") as service, patch("aicore.transport.Transport.open") as network:
            for argv in (["--offline"], ["--doctor", "--provider", "openrouter"]):
                with patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(main(["free-models", *argv]), 0)
                self.assertNotIn("synthetic-secret", out.getvalue())
                report = json.loads(out.getvalue())
                self.assertFalse(report["network_checked"] or report["entitlement_checked"])
            item, = report["records"]
            self.assertNotIn("missing_credential", item["warnings"])
            with patch.dict(os.environ, OPENROUTER_API_KEY=""):
                missing, = access_catalog("openrouter", doctor=True)["records"]
                self.assertIn("missing_credential", missing["warnings"])
            route = profiles.validate(dict(version=1, id="demo", provider="openrouter",
                model="openrouter/free", region="global", enabled=False, daily_limit=1, free_only=True))
            self.assertEqual(item["credential_env"], route["auth_env"])
            self.assertEqual(route["route"], "free_cloud")
            network.assert_not_called()
            service.assert_not_called()
