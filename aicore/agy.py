"""Text-only adapter for the official Google Antigravity CLI (agy).

The CLI owns authentication. AI Core never reads token files or forwards API
keys; the child may use only the CLI's native OS keyring sign-in.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from .errors import InvalidRequest, ProviderUnavailable

MODEL_PATTERN = re.compile(r"^gemini-[a-z0-9]+(?:[.-][a-z0-9]+)*$")
MAX_MODEL_LENGTH = 180
MAX_PROMPT_BYTES = 256_000
MAX_RESPONSE_BYTES = 1_000_000
MAX_MODELS_OUTPUT_BYTES = 256_000
MODEL_LIST_TIMEOUT = 10
AGENT_NAME = "aicore-chat-only"
REQUEST_FIELDS = frozenset({"provider", "model", "messages", "reasoning_effort", "region", "stream", "tools"})
MESSAGE_FIELDS = frozenset({"role", "content"})
TOOL_DENY_RULES = (
    "command(*)",
    "read_file(*)",
    "write_file(*)",
    "read_url(*)",
    "execute_url(*)",
    "unsandboxed(*)",
    "mcp(*)",
)


def _prompt(messages: list[dict]) -> str:
    """Serialize OpenAI-style text messages into one CLI user event."""
    if not isinstance(messages, list) or not messages:
        raise InvalidRequest("Antigravity CLI requires at least one text message")
    labels = {"system": "System", "developer": "Developer", "user": "User", "assistant": "Assistant"}
    lines = []
    for message in messages:
        if not isinstance(message, dict):
            raise InvalidRequest("Antigravity CLI supports text messages only")
        if set(message).difference(MESSAGE_FIELDS):
            raise InvalidRequest("Antigravity CLI does not support message metadata or tool messages")
        role = message.get("role")
        if role not in labels:
            raise InvalidRequest("Antigravity CLI supports text messages only; tool messages are disabled")
        content = message.get("content") or ""
        if not isinstance(content, str):
            raise InvalidRequest("Antigravity CLI supports text messages only")
        # Prevent local @path attachment syntax from turning plain text into a file attachment.
        lines.append(labels[role] + ": " + content.replace("@", "＠"))
    value = "\n\n".join(lines)
    if len(value.encode("utf-8")) > MAX_PROMPT_BYTES:
        raise InvalidRequest("Antigravity CLI prompt exceeds 256 kB")
    return value


def validate_agy_request(raw: dict) -> None:
    """Validate the safe text-only subset before the gateway reserves budget."""
    if not isinstance(raw, dict):
        raise InvalidRequest("chat request must be an object")
    unsupported = set(raw).difference(REQUEST_FIELDS)
    if unsupported:
        fields = ", ".join(sorted(str(field) for field in unsupported))
        raise InvalidRequest("Antigravity CLI does not support request options: " + fields)
    if raw.get("provider") not in (None, "agy"):
        raise InvalidRequest("Antigravity CLI adapter requires provider agy")
    if raw.get("region") not in (None, "global"):
        raise InvalidRequest("Antigravity CLI supports only the global region")
    if raw.get("stream", False) is not False:
        raise InvalidRequest("Antigravity CLI adapter supports non-streaming turns only")
    if "tools" in raw and (not isinstance(raw["tools"], list) or raw["tools"]):
        raise InvalidRequest("Antigravity CLI tools are disabled in AI Core")
    model = raw.get("model")
    if (not isinstance(model, str) or len(model) > MAX_MODEL_LENGTH
            or not MODEL_PATTERN.fullmatch(model)
            or "orchestrator" in model.split("-")):
        raise InvalidRequest("invalid Gemini model slug for Antigravity CLI")
    effort = raw.get("reasoning_effort", "auto")
    if not isinstance(effort, str) or effort not in {"auto", "low", "medium", "high", "xhigh", "max"}:
        raise InvalidRequest("Antigravity CLI supports auto, low, medium, high, xhigh, or max effort")
    _prompt(raw.get("messages"))


def _safe_environment(home: str) -> dict[str, str]:
    """Keep launch/locale and native keyring session variables only."""
    allowed = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
    env = {name: os.environ[name] for name in allowed if os.environ.get(name)}
    env["HOME"] = home
    env["USERPROFILE"] = home
    env["TMPDIR"] = home
    env["TMP"] = home
    env["TEMP"] = home
    env["XDG_CONFIG_HOME"] = str(Path(home) / ".config")
    env["XDG_CACHE_HOME"] = str(Path(home) / ".cache")
    env["XDG_DATA_HOME"] = str(Path(home) / ".local" / "share")
    env["XDG_STATE_HOME"] = str(Path(home) / ".local" / "state")
    if os.name == "nt":
        for name in ("SYSTEMROOT", "WINDIR", "PATHEXT"):
            if os.environ.get(name):
                env[name] = os.environ[name]
        env["APPDATA"] = str(Path(home) / "AppData" / "Roaming")
        env["LOCALAPPDATA"] = str(Path(home) / "AppData" / "Local")
    return env


def _install_chat_only_agent(workspace: str) -> None:
    """Create an ephemeral primary agent with a verified empty tool allowlist."""
    # Frontmatter follows https://antigravity.google/docs/subagents/: empty
    # tools plus excludeDefaultComponents removes the default tools as well.
    agent_dir = Path(workspace) / ".agents" / "agents"
    agent_dir.mkdir(parents=True, exist_ok=True)
    agent = agent_dir / (AGENT_NAME + ".md")
    agent.write_text(
        "---\n"
        f"name: {AGENT_NAME}\n"
        "description: Text-only chat with no tools.\n"
        "mainAgent: true\n"
        "subagent: false\n"
        "excludeDefaultComponents: true\n"
        "tools: []\n"
        "---\n\n"
        "# System Prompt\n"
        "Answer the supplied conversation with text only.\n",
        encoding="utf-8",
    )


def _settings_override() -> str:
    # Supported settings and CLI permissions: https://antigravity.google/schemas/v1/settings.json
    # Deny rules apply in every execution mode: https://antigravity.google/docs/permissions/
    return json.dumps({
        "agentMode": "",
        "toolPermission": "strict",
        "allowNonWorkspaceAccess": False,
        "permissions": {"deny": list(TOOL_DENY_RULES)},
    }, separators=(",", ":"))


def _normalize_usage(value: object) -> dict:
    usage = value if isinstance(value, dict) else {}

    def count(name: str) -> int | None:
        token_count = usage.get(name)
        if isinstance(token_count, int) and not isinstance(token_count, bool) and token_count >= 0:
            return token_count
        return None

    prompt_tokens = count("input_tokens")
    completion_tokens = count("output_tokens")
    total_tokens = count("total_tokens")
    if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
        total_tokens = prompt_tokens + completion_tokens
    known = prompt_tokens is not None and completion_tokens is not None and total_tokens is not None
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "known": known,
    }


def _response_from_stream(stdout: str) -> tuple[str, dict]:
    if not isinstance(stdout, str):
        raise ProviderUnavailable("Antigravity CLI returned an invalid response")
    if len(stdout.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ProviderUnavailable("Antigravity CLI response exceeds size limit")
    initialized = False
    terminal = False
    results = []
    try:
        for line in stdout.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError("invalid event")
            kind = event.get("event")
            if not initialized:
                if kind != "init":
                    raise ValueError("init must be first")
            elif terminal:
                raise ValueError("result must be terminal")
            if kind == "init":
                if initialized:
                    raise ValueError("duplicate init event")
                init = event.get("init")
                if not isinstance(init, dict) or init.get("tools") != []:
                    raise ValueError("agent tools are not empty")
                initialized = True
            elif kind == "step_update":
                step = event.get("step_update")
                if not isinstance(step, dict):
                    raise ValueError("invalid step event")
                if (step.get("step_type") in {"tool", "subagent"} or "tool_info" in step
                        or "subagent_info" in step):
                    raise ValueError("tool step observed")
            elif kind == "result":
                result = event.get("result")
                if not isinstance(result, dict):
                    raise ValueError("invalid result event")
                num_turns = result.get("num_turns")
                if num_turns is not None and (type(num_turns) is not int or num_turns != 1):
                    raise ValueError("expected one turn")
                results.append(result)
                terminal = True
            else:
                raise ValueError("unexpected stream event")
    except (TypeError, ValueError, json.JSONDecodeError):
        raise ProviderUnavailable("Antigravity CLI returned an invalid or unsafe response") from None
    if not initialized or len(results) != 1:
        raise ProviderUnavailable("Antigravity CLI returned no single terminal result")
    result = results[0]
    if result.get("status") != "SUCCESS":
        raise ProviderUnavailable("Antigravity CLI request failed")
    content = result.get("response")
    if not isinstance(content, str) or not content.strip():
        raise ProviderUnavailable("Antigravity CLI returned an empty response")
    return content.strip(), _normalize_usage(result.get("usage"))


class AgyCLIAdapter:
    def __init__(self, executable: str | None = None, *, timeout: int = 60):
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be a positive number")
        self.executable = executable
        self.timeout = timeout

    def list_models_output(self) -> str | None:
        """Return the official plain-text `agy models` output, or None if unavailable."""
        executable = self.executable or shutil.which("agy")
        if not executable:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="ai-core-agy-models-") as isolated_home:
                completed = subprocess.run(
                    [executable, "models"],
                    cwd=isolated_home,
                    env=_safe_environment(isolated_home),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=min(self.timeout, MODEL_LIST_TIMEOUT),
                    check=False,
                )
        except (subprocess.TimeoutExpired, OSError):
            return None
        output = completed.stdout
        if (completed.returncode != 0 or not isinstance(output, str)
                or not output.strip() or len(output.encode("utf-8")) > MAX_MODELS_OUTPUT_BYTES):
            return None
        return output

    def chat(self, raw: dict) -> dict:
        validate_agy_request(raw)
        model = raw["model"]
        effort = raw.get("reasoning_effort", "auto")
        prompt = _prompt(raw["messages"])
        executable = self.executable or shutil.which("agy")
        if not executable:
            raise ProviderUnavailable("install the official Antigravity CLI and sign in with agy")

        # The official streaming input protocol reads this one user event from
        # stdin; prompts and credentials are never placed in process arguments.
        input_event = json.dumps({
            "event": "user",
            "message": {"content": prompt},
        }, ensure_ascii=False, separators=(",", ":")) + "\n"
        args = [
            executable,
            "--agent", AGENT_NAME,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--settings", _settings_override(),
            "--print-timeout", f"{self.timeout:g}s",
            "--model", model,
        ]
        if effort != "auto":
            args.extend(("--effort", effort))

        try:
            with tempfile.TemporaryDirectory(prefix="ai-core-agy-") as isolated_home:
                _install_chat_only_agent(isolated_home)
                completed = subprocess.run(
                    args,
                    cwd=isolated_home,
                    env=_safe_environment(isolated_home),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    input=input_event,
                    timeout=self.timeout,
                    check=False,
                )
        except subprocess.TimeoutExpired:
            raise ProviderUnavailable("Antigravity CLI request timed out") from None
        except OSError:
            raise ProviderUnavailable("Antigravity CLI could not be started") from None
        if completed.returncode != 0:
            # Child diagnostics can contain prompts or account/session details.
            raise ProviderUnavailable("Antigravity CLI request failed; check CLI sign-in and model access")
        content, usage = _response_from_stream(completed.stdout)
        return {
            "id": "chatcmpl-" + uuid.uuid4().hex,
            "object": "chat.completion",
            "provider": "agy",
            "model": model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
            "usage": usage,
        }
