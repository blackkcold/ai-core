"""Safe text-only adapter for the official GitHub Copilot CLI.

The CLI owns authentication and model routing. AI Core does not call an
undocumented Copilot endpoint or read the CLI's credential files.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid

from .errors import InvalidRequest, ProviderUnavailable

MODEL_PATTERN = re.compile(r"^[a-zA-Z0-9_./:+-]{1,180}$")
MAX_PROMPT_BYTES = 256_000
MAX_RESPONSE_BYTES = 1_000_000


def _prompt(messages: list[dict]) -> str:
    lines = []
    labels = {"system": "System", "developer": "Developer", "user": "User", "assistant": "Assistant"}
    for message in messages:
        role = message.get("role")
        if role not in labels or message.get("tool_calls") or message.get("tool_call_id"):
            raise InvalidRequest("Copilot CLI supports text messages only; tool messages are disabled")
        content = message.get("content") or ""
        if not isinstance(content, str):
            raise InvalidRequest("Copilot CLI supports text messages only")
        # Copilot CLI treats @path as a local file attachment. Disable that syntax
        # because this adapter must never attach local files or project context.
        lines.append(labels[role] + ": " + content.replace("@", "＠"))
    value = "\n\n".join(lines)
    if len(value.encode("utf-8")) > MAX_PROMPT_BYTES:
        raise InvalidRequest("Copilot CLI prompt exceeds 256 kB")
    return value


def _safe_environment(home: str, copilot_home: str) -> dict[str, str]:
    # Keep only launch and locale variables. In particular, do not forward
    # provider API keys, GH_TOKEN or any unrelated application credentials.
    allowed = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SHELL")
    env = {name: os.environ[name] for name in allowed if os.environ.get(name)}
    env["HOME"] = home
    env["COPILOT_HOME"] = copilot_home
    # This dedicated token is the only credential copied into the isolated
    # process. Never pass GH_TOKEN, GITHUB_TOKEN, or provider API keys through.
    if os.environ.get("COPILOT_GITHUB_TOKEN"):
        env["COPILOT_GITHUB_TOKEN"] = os.environ["COPILOT_GITHUB_TOKEN"]
    env["COPILOT_AUTO_UPDATE"] = "false"
    env["GITHUB_COPILOT_PROMPT_MODE_EXTENSIONS"] = "false"
    return env


class CopilotCLIAdapter:
    def __init__(self, executable: str | None = None, *, timeout: int = 60):
        self.executable = executable
        self.timeout = timeout

    def chat(self, request: dict) -> dict:
        model = request["model"]
        if not MODEL_PATTERN.fullmatch(model):
            raise InvalidRequest("invalid Copilot model ID")
        if request.get("stream") is True:
            raise InvalidRequest("GitHub Copilot CLI does not provide gateway streaming")
        if request.get("tools") or request.get("tool_choice"):
            raise InvalidRequest("Copilot CLI tools are disabled in AI Core")
        if "temperature" in request:
            raise InvalidRequest("Copilot CLI does not expose a temperature control")
        prompt = _prompt(request["messages"])
        executable = self.executable or shutil.which("copilot")
        if not executable:
            raise ProviderUnavailable("install the official GitHub Copilot CLI and sign in")
        effort = request.get("reasoning_effort", "auto")
        if effort not in {"auto", "low", "medium", "high", "xhigh", "max"}:
            raise InvalidRequest("Copilot CLI supports low, medium, high, xhigh, or max effort")
        args = [executable, "-s", "--model=" + model,
                "--no-ask-user", "--no-auto-update", "--no-custom-instructions",
                "--disable-builtin-mcps", "--disable-client-telemetry",
                "--available-tools=ask_user",
                "--deny-tool=read", "--deny-tool=write",
                "--deny-tool=shell", "--deny-tool=url", "--deny-tool=memory"]
        if effort != "auto":
            args.extend(("--effort", effort))
        home = os.path.expanduser("~")
        try:
            with tempfile.TemporaryDirectory(prefix="ai-core-copilot-") as isolated_home:
                completed = subprocess.run(
                    args, cwd=isolated_home,
                    env=_safe_environment(home, isolated_home),
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace",
                    input=prompt, timeout=self.timeout, check=False,
                )
        except subprocess.TimeoutExpired:
            raise ProviderUnavailable("Copilot CLI request timed out") from None
        except OSError:
            raise ProviderUnavailable("Copilot CLI could not be started") from None
        if completed.returncode != 0:
            # The child output can contain prompt or session details; never echo it.
            raise ProviderUnavailable(
                "Copilot CLI request failed; sign in with `copilot login` or set COPILOT_GITHUB_TOKEN, "
                "then check the selected model and account access")
        content = completed.stdout.strip()
        if not content:
            raise ProviderUnavailable("Copilot CLI returned an empty response")
        if len(content.encode("utf-8")) > MAX_RESPONSE_BYTES:
            raise ProviderUnavailable("Copilot CLI response exceeds size limit")
        return {
            "id": "chatcmpl-" + uuid.uuid4().hex,
            "object": "chat.completion",
            "provider": "github-copilot-cli",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": None, "completion_tokens": None,
                      "total_tokens": None, "known": False},
        }
