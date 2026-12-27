import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from aicore import Settings, profiles
from aicore.cli import main
from aicore.errors import BudgetExceeded, InvalidRequest, MissingCredential, ProviderUnavailable
from aicore.llm import ChatGateway
from aicore.registry import RegistryError, get_provider
from aicore.store import Store


LOCAL = dict(version=1, id="workbench", provider="ollama-local", model="fixture:latest",
             region="local", enabled=True, free_only=True, daily_limit=3)
CLOUD = dict(LOCAL, provider="deepseek", model="fixture", region="global", free_only=False)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.transport = Mock()
        self.ask = self.transport.request_json
        self.settings = Settings()

    def chat(self, raw, prompt="example"):
        return profiles.chat(raw, prompt, self.settings, self.db, transport=self.transport)

    def test_exact_fields_and_types(self):
        for key, value in (("id", "openai"), ("id", "auto"), ("id", "../x"),
                           ("provider", "auto"), ("provider", "command-code"),
                           ("provider", "github-copilot-cli"), ("provider", []),
                           ("version", True), ("version", 2), ("version", 1.0),
                           ("enabled", 1), ("daily_limit", False), ("daily_limit", -1),
                           ("daily_limit", 10001), ("free_only", "false"),
                           ("region", "global"), ("model", "auto"), ("model", "test:cloud"),
                           ("key_env", "OTHER"), ("api_key", "sensitive"),
                           ("endpoint", "https://example.org"), ("headers", {}),
                           ("base_url", "http://127.0.0.1"), ("command", "run"),
                           ("catalog", "remote"), ("protocol", "openai")):
            with self.subTest(field=key), self.assertRaises(InvalidRequest):
                self.chat({**LOCAL, key: value})
        for field in LOCAL:
            with self.assertRaises(InvalidRequest):
                profiles.validate({k: v for k, v in LOCAL.items() if k != field})
        self.ask.assert_not_called()

    def test_file_boundary_and_redaction(self):
        for path in ("https://example.org/profile", "//remote/share/file"):
            with self.assertRaises(InvalidRequest):
                profiles.load_profile(path)
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "profile.json"
            for content in (b"secret", b" " * 16385, b'{"id":"secret","id":"secret"}',
                            json.dumps(dict(LOCAL, token="secret")).encode(), b"\xff"):
                file.write_bytes(content)
                with patch("sys.stderr", new_callable=io.StringIO) as errors:
                    self.assertEqual(main(["profile", "validate", str(file)]), 2)
                    self.assertNotIn("secret", errors.getvalue())
            file.write_text(json.dumps(LOCAL), encoding="utf-8-sig")
            self.assertEqual(profiles.load_profile(file), LOCAL)

    def test_schema_and_registry_agree(self):
        schema = Path(__file__).resolve().parents[1] / "contracts/profile/v1/profile.schema.json"
        doc = json.loads(schema.read_text())
        self.assertEqual(set(doc["required"]), set(LOCAL))
        self.assertEqual(set(doc["properties"]["provider"]["enum"]), set(profiles._ROUTES))
        for name in profiles._ROUTES:
            p = get_provider(name)
            raw = dict(CLOUD, provider=name, region=p.regions[0])
            result = profiles.validate(raw)
            self.assertEqual(result["protocol"], p.protocol)
            self.assertEqual(result["endpoint"], p.endpoint(raw["region"]))
            self.assertEqual(result["auth_env"], p.key_env or None)
            self.assertEqual(result["docs"], p.docs)
        with self.assertRaises(RegistryError):
            get_provider(LOCAL["id"])

    def test_legacy_gateway_cannot_select_profile(self):
        gateway = ChatGateway(self.db, self.transport)
        with self.assertRaises(RegistryError):
            gateway.chat({"provider": "workbench", "model": "fixture",
                          "messages": [{"role": "user", "content": "example"}],
                          "profile": LOCAL})
        with self.assertRaises(InvalidRequest):
            self.chat(LOCAL, {"provider": "openai"})
        self.ask.assert_not_called()

    def test_disabled_and_zero_limit(self):
        with self.assertRaises(InvalidRequest):
            self.chat(dict(LOCAL, enabled=False))
        with self.assertRaises(BudgetExceeded):
            self.chat(dict(LOCAL, daily_limit=0))
        self.ask.assert_not_called()
        self.assertEqual(self.db.usage(), [])

    def test_ollama_exact_model_and_cloud_proxy_refresh(self):
        self.settings = Settings(llm_daily_limit=5)
        self.ask.side_effect = [
            {"models": [{"name": "fixture:latest"}]}, {"message": {"content": "ok"}},
            {"models": [{"name": "fixture:latest", "remote_host": "example.org"}]},
            {"models": [{"name": "fixture:latest"}]},
        ]
        self.assertEqual(self.chat(LOCAL)["choices"][0]["message"]["content"], "ok")
        self.assertEqual(self.ask.call_args.args[1], "http://127.0.0.1:11434/api/chat")
        with self.assertRaises(InvalidRequest):
            self.chat(LOCAL)
        with self.assertRaises(InvalidRequest):
            self.chat(dict(LOCAL, model="fixture"))
        self.assertEqual([c.args[0] for c in self.ask.call_args_list], ["GET", "POST", "GET", "GET"])
        self.assertEqual(self.db.quota_snapshot("llm:global")["used_today"], 0)

    @patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""})
    def test_offline_doctor_and_missing_key(self):
        report = profiles.doctor(CLOUD, self.settings, self.db)
        self.assertFalse(report["ready"])
        self.assertFalse(report["network_checked"])
        self.assertEqual(report["problems"], ["missing_credential", "budget_exhausted"])
        with self.assertRaises(MissingCredential):
            self.chat(CLOUD)
        self.ask.assert_not_called()

    @patch.dict(os.environ, {"DEEPSEEK_API_KEY": "synthetic-only"})
    def test_paid_requires_both_budgets_and_never_falls_back(self):
        with self.assertRaises(InvalidRequest):
            self.chat(dict(CLOUD, free_only=True))
        with self.assertRaises(BudgetExceeded):
            self.chat(CLOUD)
        self.ask.assert_not_called()
        self.settings = Settings(llm_daily_limit=1)
        self.assertNotIn("synthetic-only", json.dumps(profiles.doctor(CLOUD, self.settings, self.db)))
        self.ask.side_effect = ValueError("synthetic-only")
        with self.assertRaises(ProviderUnavailable) as failure:
            self.chat(CLOUD)
        self.assertNotIn("synthetic-only", str(failure.exception))
        with self.assertRaises(BudgetExceeded):
            self.chat(dict(CLOUD, id="other"))
        self.assertEqual(self.ask.call_count, 1)
        self.assertEqual(self.ask.call_args.args[1], "https://api.deepseek.com/chat/completions")
        self.assertEqual(self.db.quota_snapshot("profile:workbench")["used_today"], 1)

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic-only"})
    def test_only_exact_free_cloud_route(self):
        raw = dict(CLOUD, provider="openrouter", model="openrouter/free", free_only=True)
        self.settings = Settings(free_cloud_daily_limit=1)
        self.ask.return_value = {"choices": [{"message": {"content": "ok"}}]}
        with self.assertRaises(InvalidRequest):
            self.chat(dict(raw, model="other:free"))
        self.chat(raw)
        with self.assertRaises(BudgetExceeded):
            self.chat(dict(raw, id="another"))
        self.assertEqual(self.ask.call_count, 1)
        self.assertEqual(self.db.quota_snapshot("llm:global")["used_today"], 0)
        self.assertEqual(self.db.quota_snapshot("llm:free")["used_today"], 1)
