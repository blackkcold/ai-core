import os
import unittest
from unittest.mock import patch
from aicore.models import ModelCatalog, _agy_models
from aicore.errors import InvalidRequest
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

    def test_agy_text_catalog_filters_other_brands_and_maps_verified_effort(self):
        output = (
            "gemini-4-neon-high           Gemini 4 Neon (High)\n"
            "gemini-4-neon-medium         Gemini 4 Neon (Medium)\n"
            "gemini-4-neon-low            Gemini 4 Neon (Low)\n"
            "gemini-4-neon-xhigh          Gemini 4 Neon (XHigh)\n"
            "gemini-4-hydrogen            Gemini 4 Hydrogen\n"
            "gemini-pro-orchestrator-neon  Orchestrator (Neon)\n"
            "claude-sonnet-5-5            Claude Sonnet 5.5\n"
        )
        models = _agy_models(output, "https://example.invalid/pricing")
        self.assertEqual([row["id"] for row in models], [
            "gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-neon-low",
            "gemini-4-neon-xhigh", "gemini-4-hydrogen"])
        levels = models[0]["capabilities"]["reasoning_effort"]
        self.assertEqual(levels["supported_levels"], ["low", "medium", "high", "xhigh"])
        self.assertEqual(levels["parameter"], "--effort")
        self.assertTrue(levels["verified"])
        self.assertEqual(models[-1]["capabilities"]["reasoning_effort"]["source"],
                         "official_model_docs")

    def test_agy_catalog_is_on_demand_cached_and_global_region_aliases_default(self):
        output = "gemini-4-neon-high    Gemini 4 Neon (High)\n"
        with patch("aicore.models.AgyCLIAdapter") as cli:
            cli.return_value.list_models_output.return_value = output
            first = self.catalog.list("agy", tenant="project-a")
            cached = self.catalog.list("agy", tenant="project-a", region="global")
            model = self.catalog.cached_model("agy", "gemini-4-neon-high",
                                              tenant="project-a", region="global")
        self.assertEqual(first["source"], "provider_cli")
        self.assertEqual(cached["source"], "cached_provider_cli")
        self.assertEqual(cli.call_count, 1)
        self.assertEqual(model["capabilities"]["reasoning_effort"]["supported_levels"], ["high"])
        with self.assertRaises(InvalidRequest):
            self.catalog.list("agy", region="cn")

    def test_agy_missing_or_unparseable_cli_uses_short_manual_cache(self):
        with patch("aicore.models.AgyCLIAdapter") as cli:
            cli.return_value.list_models_output.return_value = "catalog format changed\n"
            first = self.catalog.list("agy")
            again = self.catalog.list("agy")
        self.assertEqual(first["source"], "manual_required")
        self.assertEqual(again["source"], "cached_provider_cli")
        self.assertEqual(first["models"], [])
        cli.assert_called_once()

    def test_agy_does_not_probe_on_catalog_object_creation(self):
        store = Store()
        try:
            with patch("aicore.models.AgyCLIAdapter") as cli:
                ModelCatalog(store)
            cli.assert_not_called()
        finally:
            store.close()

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
