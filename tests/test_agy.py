import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aicore.agy import AgyCLIAdapter, MAX_MODELS_OUTPUT_BYTES, MAX_RESPONSE_BYTES, TOOL_DENY_RULES, validate_agy_request
from aicore.errors import InvalidRequest, ProviderUnavailable


def stream_output(response="answer", *, status="SUCCESS", tools=None, usage=None):
    result = {"status": status, "response": response, "num_turns": 1}
    if usage is not None:
        result["usage"] = usage
    events = [
        {"event": "init", "init": {"cwd": "/tmp/isolated", "tools": [] if tools is None else tools}},
        {"event": "step_update", "step_update": {"state": "DONE", "step_type": "agent_response"}},
        {"event": "result", "result": result},
    ]
    return "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)


class AgyCLIAdapterTests(unittest.TestCase):
    def test_chat_uses_single_stdin_event_empty_tools_isolation_and_normalized_shape(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy", timeout=17)
        request = {
            "model": "gemini-3.1-pro-high",
            "reasoning_effort": "high",
            "stream": False,
            "tools": [],
            "messages": [
                {"role": "system", "content": "system guidance"},
                {"role": "developer", "content": "developer guidance"},
                {"role": "user", "content": "private @file question"},
            ],
        }
        completed = SimpleNamespace(returncode=0, stdout=stream_output(
            "answer\n", usage={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}))
        secrets = {
            "PATH": "/usr/bin",
            "HOME": "/private/user-home",
            "GEMINI_API_KEY": "must-not-forward",
            "GOOGLE_API_KEY": "must-not-forward",
            "GOOGLE_APPLICATION_CREDENTIALS": "/private/key.json",
            "AGY_ADC_AUTH": "true",
            "OPENAI_API_KEY": "must-not-forward",
            "GH_TOKEN": "must-not-forward",
            "XDG_CONFIG_HOME": "/private/user-config",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/private/keyring-session",
            "XDG_RUNTIME_DIR": "/private/runtime",
        }
        captured = {}
        def fake_run(*args, **kwargs):
            agent_file = Path(kwargs["cwd"]) / ".agents" / "agents" / "aicore-chat-only.md"
            captured["agent_config"] = agent_file.read_text(encoding="utf-8")
            captured["settings"] = json.loads(args[0][args[0].index("--settings") + 1])
            return completed

        with patch.dict(os.environ, secrets, clear=True), \
             patch("aicore.agy.subprocess.run", side_effect=fake_run) as run:
            response = adapter.chat(request)

        args = run.call_args.args[0]
        kwargs = run.call_args.kwargs
        self.assertNotIn("private @file question", args)
        self.assertNotIn("-p", args)
        self.assertIn("--input-format", args)
        self.assertIn("stream-json", args)
        self.assertIn("--output-format", args)
        self.assertIn("--disable-slash-commands", args)
        self.assertIn("--agent", args)
        self.assertIn("aicore-chat-only", args)
        self.assertIn("--model", args)
        self.assertIn("gemini-3.1-pro-high", args)
        self.assertIn("--effort", args)
        self.assertEqual(args[args.index("--effort") + 1], "high")
        self.assertEqual(args[args.index("--print-timeout") + 1], "17s")
        self.assertNotIn("stdin", kwargs)  # input= makes subprocess.run create the pipe.
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["input"].count("\n"), 1)
        event = json.loads(kwargs["input"])
        self.assertEqual(event["event"], "user")
        self.assertEqual(event["message"]["content"],
                         "System: system guidance\n\nDeveloper: developer guidance\n\nUser: private ＠file question")
        self.assertNotIn("@file", event["message"]["content"])
        self.assertTrue(Path(kwargs["cwd"]).name.startswith("ai-core-agy-"))
        self.assertEqual(kwargs["env"]["HOME"], kwargs["cwd"])
        self.assertEqual(kwargs["env"]["XDG_CONFIG_HOME"], str(Path(kwargs["cwd"]) / ".config"))
        self.assertEqual(kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"], secrets["DBUS_SESSION_BUS_ADDRESS"])
        self.assertEqual(kwargs["env"]["XDG_RUNTIME_DIR"], secrets["XDG_RUNTIME_DIR"])
        self.assertNotEqual(kwargs["env"]["XDG_CONFIG_HOME"], secrets["XDG_CONFIG_HOME"])
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
                     "AGY_ADC_AUTH", "OPENAI_API_KEY", "GH_TOKEN"):
            self.assertNotIn(name, kwargs["env"])
        settings = captured["settings"]
        self.assertEqual(settings["agentMode"], "")
        self.assertEqual(settings["toolPermission"], "strict")
        self.assertFalse(settings["allowNonWorkspaceAccess"])
        self.assertEqual(tuple(settings["permissions"]["deny"]), TOOL_DENY_RULES)
        agent_config = captured["agent_config"]
        self.assertIn("mainAgent: true", agent_config)
        self.assertIn("subagent: false", agent_config)
        self.assertIn("excludeDefaultComponents: true", agent_config)
        self.assertIn("tools: []", agent_config)
        self.assertEqual(response["provider"], "agy")
        self.assertEqual(response["model"], "gemini-3.1-pro-high")
        self.assertEqual(response["object"], "chat.completion")
        self.assertEqual(response["choices"][0]["message"]["content"], "answer")
        self.assertEqual(response["choices"][0]["finish_reason"], "stop")
        self.assertEqual(response["usage"], {
            "prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5, "known": True})

    def test_auto_effort_is_omitted_and_usage_is_unknown_when_absent(self):
        completed = SimpleNamespace(returncode=0, stdout=stream_output("answer"))
        with patch("aicore.agy.subprocess.run", return_value=completed) as run:
            response = AgyCLIAdapter(executable="/usr/bin/agy").chat({
                "model": "gemini-4-hydrogen-medium",
                "messages": [{"role": "user", "content": "hi"}],
            })
        args = run.call_args.args[0]
        self.assertNotIn("--effort", args)
        self.assertFalse(response["usage"]["known"])

    def test_request_validator_rejects_invalid_models_and_unsupported_capabilities(self):
        base = {"model": "gemini-4-hydrogen-medium", "messages": [{"role": "user", "content": "hi"}]}
        invalid_requests = [
            {**base, "model": "orchestrator"},
            {**base, "model": "gemini-pro-orchestrator-neon"},
            {**base, "model": "gemini-4-neon;bad"},
            {**base, "model": "gemini-" + "a" * 180},
            {**base, "provider": "other"},
            {**base, "max_tokens": 10},
            {**base, "session_id": "session-1"},
            {**base, "response_format": {"type": "json_object"}},
            {**base, "stream": True},
            {**base, "stream": 0},
            {**base, "tools": None},
            {**base, "reasoning_effort": "none"},
            {**base, "reasoning_effort": "minimal"},
            {**base, "tools": [{"type": "function"}]},
            {**base, "tool_choice": "auto"},
            {**base, "temperature": 0.5},
            {**base, "messages": [{"role": "tool", "content": "result"}]},
            {**base, "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]},
            {**base, "messages": [{"role": "assistant", "content": "hi", "reasoning_content": "hidden"}]},
            {**base, "messages": [{"role": "assistant", "content": "hi", "encrypted_content": "opaque"}]},
            {**base, "messages": [{"role": "assistant", "content": "hi", "tool_calls": []}]},
        ]
        for request in invalid_requests:
            with self.subTest(request=request), self.assertRaises(InvalidRequest):
                validate_agy_request(request)

    def test_chat_rejects_invalid_requests_before_starting_cli(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy")
        with patch("aicore.agy.subprocess.run") as run:
            with self.assertRaises(InvalidRequest):
                adapter.chat({"model": "gemini-pro-orchestrator", "messages": []})
        run.assert_not_called()

    def test_list_models_uses_only_standalone_cli_in_isolated_context(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy", timeout=30)
        output = "gemini-4-neon-high    Gemini 4 Neon (High)\n"
        completed = SimpleNamespace(returncode=0, stdout=output)
        secrets = {
            "PATH": "/usr/bin",
            "HOME": "/private/user-home",
            "GEMINI_API_KEY": "must-not-forward",
            "GOOGLE_API_KEY": "must-not-forward",
            "GOOGLE_APPLICATION_CREDENTIALS": "/private/key.json",
            "AGY_ADC_AUTH": "true",
            "OPENAI_API_KEY": "must-not-forward",
        }
        captured = {}
        def fake_run(*args, **kwargs):
            captured["cwd_entries"] = list(Path(kwargs["cwd"]).iterdir())
            return completed

        with patch.dict(os.environ, secrets, clear=True), \
             patch("aicore.agy.subprocess.run", side_effect=fake_run) as run:
            result = adapter.list_models_output()
        self.assertEqual(result, output)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/agy", "models"])
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 10)
        self.assertEqual(kwargs["env"]["HOME"], kwargs["cwd"])
        self.assertTrue(Path(kwargs["cwd"]).name.startswith("ai-core-agy-models-"))
        self.assertEqual(captured["cwd_entries"], [])
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
                     "AGY_ADC_AUTH", "OPENAI_API_KEY"):
            self.assertNotIn(name, kwargs["env"])

    def test_list_models_returns_none_on_failure_or_oversized_output(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy")
        for completed in (
            SimpleNamespace(returncode=1, stdout="private diagnostic"),
            SimpleNamespace(returncode=0, stdout="x" * (MAX_MODELS_OUTPUT_BYTES + 1)),
        ):
            with patch("aicore.agy.subprocess.run", return_value=completed):
                self.assertIsNone(adapter.list_models_output())

    def test_fails_closed_on_nonempty_tools_or_non_success_terminal_result(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy")
        request = {"model": "gemini-4-neon-high", "messages": [{"role": "user", "content": "hi"}]}
        for stdout in (stream_output("answer", tools=["run_command"]),
                       stream_output("answer", status="ERROR"),
                       "{invalid json}\n",
                       "{\"event\":\"init\",\"init\":{\"tools\":[]}}\n"):
            with self.subTest(stdout=stdout[:40]), \
                 patch("aicore.agy.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=stdout)):
                with self.assertRaises(ProviderUnavailable):
                    adapter.chat(request)

    def test_fails_closed_on_tool_or_subagent_step_and_oversized_output(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy")
        request = {"model": "gemini-4-neon-high", "messages": [{"role": "user", "content": "hi"}]}
        tool_step = "\n".join([
            json.dumps({"event": "init", "init": {"tools": []}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "tool_name": "run_command"}}),
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "answer"}}),
        ])
        subagent_step = "\n".join([
            json.dumps({"event": "init", "init": {"tools": []}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "subagent", "subagent_info": {}}}),
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "answer"}}),
        ])
        oversized = "x" * (MAX_RESPONSE_BYTES + 1)
        for stdout in (tool_step, subagent_step, oversized):
            with self.subTest(size=len(stdout)), \
                 patch("aicore.agy.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=stdout)):
                with self.assertRaises(ProviderUnavailable):
                    adapter.chat(request)

    def test_rejects_misordered_or_multi_turn_streams(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy")
        request = {"model": "gemini-4-neon-high", "messages": [{"role": "user", "content": "hi"}]}
        init = {"event": "init", "init": {"tools": []}}
        result = {"event": "result", "result": {"status": "SUCCESS", "response": "answer", "num_turns": 1}}
        step = {"event": "step_update", "step_update": {"step_type": "agent_response"}}
        multi_turn = {"event": "result", "result": {"status": "SUCCESS", "response": "answer", "num_turns": 2}}
        invalid_streams = (
            json.dumps(result) + "\n" + json.dumps(init),
            json.dumps(init) + "\n" + json.dumps(result) + "\n" + json.dumps(step),
            json.dumps(init) + "\n" + json.dumps(multi_turn),
        )
        for stdout in invalid_streams:
            with self.subTest(stdout=stdout), \
                 patch("aicore.agy.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=stdout)):
                with self.assertRaises(ProviderUnavailable):
                    adapter.chat(request)

    @unittest.skipUnless(os.name == "posix", "fake executable subprocess test uses a POSIX shebang")
    def test_fake_executable_round_trips_real_subprocess_protocol(self):
        with tempfile.TemporaryDirectory(prefix="agy-fake-test-") as fake_dir:
            fake = Path(fake_dir) / "agy-fake"
            fake.write_text("#!" + sys.executable + "\n" + textwrap.dedent('''\
                import json
                import sys
                from pathlib import Path

                args = sys.argv[1:]
                assert args[args.index("--agent") + 1] == "aicore-chat-only"
                assert args[args.index("--input-format") + 1] == "stream-json"
                assert args[args.index("--output-format") + 1] == "stream-json"
                assert args[args.index("--model") + 1] == "gemini-4-neon-high"
                assert Path.cwd().name.startswith("ai-core-agy-")
                assert Path.home().resolve() == Path.cwd().resolve()
                assert (Path.cwd() / ".agents").is_dir()
                assert not (Path.cwd() / "aicore").exists()
                assert not (Path.cwd() / "tests").exists()
                assert not (Path.cwd() / "README.md").exists()
                agent = Path.cwd() / ".agents" / "agents" / "aicore-chat-only.md"
                assert "excludeDefaultComponents: true" in agent.read_text(encoding="utf-8")
                assert "tools: []" in agent.read_text(encoding="utf-8")
                settings = json.loads(args[args.index("--settings") + 1])
                assert settings["permissions"]["deny"]
                line = sys.stdin.readline()
                assert line.endswith("\\n")
                assert not sys.stdin.readline()
                event = json.loads(line)
                assert event["event"] == "user"
                assert event["message"]["content"] == "User: offline question"
                print(json.dumps({"event": "init", "init": {"cwd": str(Path.cwd()), "tools": []}}))
                print(json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE"}}))
                print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "offline answer", "usage": {"input_tokens": 4, "output_tokens": 2, "total_tokens": 6}}}))
            '''), encoding="utf-8")
            fake.chmod(0o700)
            response = AgyCLIAdapter(executable=str(fake), timeout=5).chat({
                "model": "gemini-4-neon-high",
                "stream": False,
                "tools": [],
                "messages": [{"role": "user", "content": "offline question"}],
            })
        self.assertEqual(response["choices"][0]["message"]["content"], "offline answer")
        self.assertEqual(response["usage"]["total_tokens"], 6)

    def test_timeout_and_nonzero_exit_do_not_expose_child_output(self):
        adapter = AgyCLIAdapter(executable="/usr/bin/agy", timeout=3)
        request = {"model": "gemini-4-neon-high", "messages": [{"role": "user", "content": "hi"}]}
        with patch("aicore.agy.subprocess.run", side_effect=subprocess.TimeoutExpired("agy", 3)):
            with self.assertRaisesRegex(ProviderUnavailable, "timed out"):
                adapter.chat(request)
        with patch("aicore.agy.subprocess.run", return_value=SimpleNamespace(returncode=1, stdout="secret prompt dump")):
            with self.assertRaises(ProviderUnavailable) as caught:
                adapter.chat(request)
        self.assertNotIn("secret prompt dump", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
