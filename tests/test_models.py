import os
import unittest
from unittest.mock import patch
from aicore.models import ModelCatalog
from aicore.store import Store


class FakeTransport:
    def __init__(self):
        self.calls = []
    def request_json(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/api/show"):
            return {"thinking": {"values": ["low", "medium", "high"], "default": "medium"},
                    "capabilities": ["completion", "thinking"]}
        if "/api/tags" in url:
            return {"models": [{"name": "llama3.2:latest"}, {"name": "gpt-oss:latest"}]}
        if "generativelanguage" in url:
            return {"models": [{"name": "models/gemini-2.5-flash",
                                "supportedGenerationMethods": ["generateContent"]}]}
        return {"data": [{"id": "deepseek-chat", "object": "model"}]}


class ModelsTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.transport = FakeTransport()
        self.catalog = ModelCatalog(self.store, self.transport)

    def tearDown(self):
        self.store.close()

    def test_official_api_and_cache(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fake"}):
            result = self.catalog.list("deepseek")
            cached = self.catalog.list("deepseek")
        self.assertEqual(result["source"], "provider_api")
        self.assertEqual(result["models"][0]["id"], "deepseek-chat")
        self.assertEqual(cached["source"], "cached_provider_api")
        self.assertEqual(len(self.transport.calls), 1)

    def test_missing_credential(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            result = self.catalog.list("deepseek")
        self.assertEqual(result["source"], "credentials_required")
        self.assertFalse(result["models"])

    def test_manual_models_are_not_invented(self):
        self.assertEqual(self.catalog.list("glm")["source"], "manual_required")

    def test_ollama_local(self):
        result = self.catalog.list("ollama-local")
        self.assertEqual(result["models"][0]["id"], "llama3.2:latest")

    def test_gemini_model_prefix(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake"}):
            result = self.catalog.list("gemini")
        self.assertEqual(result["models"][0]["id"], "gemini-2.5-flash")
        self.assertTrue(result["models"][0]["capabilities_verified"])

    def test_provider_endpoints_and_region(self):
        self.assertEqual(self.catalog.list("opencode-zen")["models"][0]["id"], "deepseek-chat")
        self.assertTrue(self.transport.calls[-1][1].startswith("https://opencode.ai/inference/v1/models"))
        with patch.dict(os.environ, {"TENCENT_TOKENHUB_API_KEY": "fake"}):
            self.catalog.list("tencent-tokenhub", region="intl")
        self.assertEqual(self.transport.calls[-1][1],
                         "https://tokenhub-intl.tencentmaas.com/v1/models")

    def test_deepseek_none_is_provider_specific(self):
        from aicore.models import _reasoning_levels
        row = {"effort": {"supported_levels": ["low", "high", "max"]}}
        self.assertEqual(_reasoning_levels(row, "deepseek", "deepseek-flash"),
                         ["none", "low", "high", "max"])
        self.assertEqual(_reasoning_levels(row, "opencode-zen", "model-a"),
                         ["low", "high", "max"])

    def test_ollama_show_capabilities_cached_on_demand(self):
        self.catalog.list("ollama-local")
        before = len(self.transport.calls)
        model = self.catalog.model_capabilities("ollama-local", "gpt-oss:latest")
        again = self.catalog.model_capabilities("ollama-local", "gpt-oss:latest")
        self.assertEqual(len(self.transport.calls), before + 1)
        self.assertEqual(model["capabilities"]["reasoning_effort"], {
            "supported_levels": ["low", "medium", "high"], "parameter": "think",
            "verified": True, "source": "ollama_api_show"})
        self.assertEqual(again["capabilities"]["thinking_controls"]["default"], "medium")

    def test_reasoning_effort_is_published_for_known_deepseek_model(self):
        model = self.catalog.model_capabilities("deepseek", "deepseek-flash")
        self.assertEqual(model["capabilities"]["reasoning_effort"]["supported_levels"],
                         ["none", "low", "high", "max"])
        self.assertEqual(model["capabilities"]["reasoning_effort"]["source"],
                         "documented_deepseek_model_family")


if __name__ == "__main__":
    unittest.main()
