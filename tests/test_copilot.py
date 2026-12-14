import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aicore.copilot import CopilotCLIAdapter
from aicore.errors import InvalidRequest


class CopilotCLITests(unittest.TestCase):
    def test_isolated_cli_pipes_prompt_and_only_passes_dedicated_token(self):
        adapter = CopilotCLIAdapter(executable="/usr/bin/copilot")
        request = {"model": "gpt-5.3-codex", "reasoning_effort": "high",
                   "messages": [{"role": "user", "content": "private @file note"}]}
        completed = SimpleNamespace(returncode=0, stdout="answer\n", stderr="")
        with patch.dict(os.environ, {"COPILOT_GITHUB_TOKEN": "dedicated-secret",
                                     "GH_TOKEN": "do-not-forward",
                                     "GITHUB_TOKEN": "do-not-forward-either",
                                     "OPENAI_API_KEY": "do-not-forward"}, clear=True), \
             patch("aicore.copilot.subprocess.run", return_value=completed) as run:
            response = adapter.chat(request)

        args = run.call_args.args[0]
        kwargs = run.call_args.kwargs
        self.assertNotIn("private @file note", args)
        self.assertNotIn("-p", args)
        self.assertEqual(kwargs["input"], "User: private ＠file note")
        self.assertTrue(kwargs["cwd"].startswith("/tmp/") or "/ai-core-copilot-" in kwargs["cwd"])
        self.assertEqual(kwargs["env"]["COPILOT_GITHUB_TOKEN"], "dedicated-secret")
        self.assertNotIn("GH_TOKEN", kwargs["env"])
        self.assertNotIn("GITHUB_TOKEN", kwargs["env"])
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertIn("--deny-tool=read", args)
        self.assertIn("--deny-tool=write", args)
        self.assertIn("--deny-tool=shell", args)
        self.assertIn("--deny-tool=url", args)
        self.assertIn("--disable-builtin-mcps", args)
        self.assertIn("--disable-client-telemetry", args)
        self.assertIn("--available-tools=ask_user", args)
        self.assertIn("--no-ask-user", args)
        self.assertNotIn("--available-tools=", args)
        self.assertIn("--effort", args)
        self.assertEqual(response["choices"][0]["message"]["content"], "answer")

    def test_cli_rejects_stream_tools_and_unknown_effort(self):
        base = {"model": "gpt-5.3-codex", "messages": [{"role": "user", "content": "hi"}]}
        with self.assertRaises(InvalidRequest):
            CopilotCLIAdapter(executable="/usr/bin/copilot").chat({**base, "stream": True})
        with self.assertRaises(InvalidRequest):
            CopilotCLIAdapter(executable="/usr/bin/copilot").chat({**base, "tools": [{}]})
        with self.assertRaises(InvalidRequest):
            CopilotCLIAdapter(executable="/usr/bin/copilot").chat({**base, "reasoning_effort": "none"})


if __name__ == "__main__":
    unittest.main()
