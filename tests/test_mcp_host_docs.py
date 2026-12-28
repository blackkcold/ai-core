"""Keep the local MCP host examples opt-in and safe for static inspection."""
import json
from pathlib import Path
import re
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
HEADING = "#### Host-specific local MCP configuration"
ANCHOR = "docs/INTEGRATION.md#host-specific-local-mcp-configuration"


class HostDocsTests(unittest.TestCase):
    def setUp(self):
        document = (ROOT / "docs/INTEGRATION.md").read_text(encoding="utf-8")
        self.section = document.split(HEADING, 1)[1].split(
            "The [official signed identity directory]", 1)[0]

    def block(self, language):
        match = re.search(r"```" + language + r"\n(.*?)\n```", self.section, re.S)
        self.assertIsNotNone(match)
        return match.group(1)

    def test_codex_example_only_exposes_static_tool(self):
        servers = tomllib.loads(self.block("toml"))["mcp_servers"]
        self.assertEqual(set(servers), {"ai-core"})
        server = servers["ai-core"]
        self.assertEqual(server["command"], "/absolute/path/to/venv/bin/python")
        self.assertEqual(server["args"], ["-B", "-m", "aicore.mcp"])
        self.assertEqual(server["enabled_tools"], ["list_providers"])
        self.assertEqual(server["env"], {"AI_CORE_STATE_DB": ":memory:"})

    def test_opencode_v2_example_is_disabled_without_credentials(self):
        servers = json.loads(self.block("json"))["mcp"]["servers"]
        self.assertEqual(set(servers), {"ai-core"})
        server = servers["ai-core"]
        self.assertEqual(server["type"], "local")
        self.assertEqual(server["command"], [
            "/absolute/path/to/venv/bin/python", "-B", "-m", "aicore.mcp"])
        self.assertIs(server["disabled"], True)
        self.assertEqual(server["protocol"], "legacy")
        self.assertEqual(server["environment"], {"AI_CORE_STATE_DB": ":memory:"})

    def test_bilingual_readme_points_to_host_examples(self):
        for filename in ("README.md", "README.zh-CN.md"):
            self.assertIn(ANCHOR, (ROOT / filename).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
