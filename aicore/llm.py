"""Native/OpenAI-compatible chat adapter with tools and normalized SSE streams.

Only pre-registered providers may be addressed. No autonomous tool execution.
A returned tool call is inert data until a calling application authorizes it.
All billable chat calls require an explicit model name and a configured key.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from urllib.parse import quote

from . import router_usage
from .errors import InvalidRequest, MissingCredential, ProviderUnavailable
from .models import ModelCatalog, credential_headers
from .registry import get_provider
from .store import Store
from .transport import Transport
from .copilot import CopilotCLIAdapter
from .agy import AgyCLIAdapter, validate_agy_request
from .free import LOCAL_PROVIDERS, choose_free_model, local_is_unmetered, free_cloud_route

MODEL_PATTERN = re.compile(r"^[a-zA-Z0-9_./:+-]{1,180}$")
MAX_REQUEST_BYTES = 256_000
MAX_STREAM_BYTES = 8_000_000
COMMAND_CODE_SESSION_HEADERS = (
    "CommandCode-Session-Id", "X-Claude-Code-Session-Id", "session-id",
    "session_id", "x-session-affinity", "x-deepseek-harness-session-id",
    "agent-session-id", "x-session-id",
)


def command_code_session_id(value: object) -> str:
    # Printable ASCII, excluding ambiguous HTTP whitespace and placeholder literals.
    if (not isinstance(value, str) or not re.fullmatch(r"[ -~]{1,256}", value)
            or value != value.strip() or value.lower() in {"null", "undefined"}):
        raise InvalidRequest("invalid Command Code session_id")
    return value



def validate_chat(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise InvalidRequest("chat request must be an object")
    provider, model = raw.get("provider"), raw.get("model")
    if not isinstance(provider, str) or not isinstance(model, str) or not MODEL_PATTERN.fullmatch(model):
        raise InvalidRequest("provider and exact model ID are required")
    messages = raw.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 80:
        raise InvalidRequest("messages must contain 1..80 entries")
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in {
                "system", "developer", "user", "assistant", "tool"}:
            raise InvalidRequest("invalid message role")
        if not isinstance(message.get("content", ""), (str, list, type(None))):
            raise InvalidRequest("invalid message content")
        for field in ("reasoning_content", "encrypted_content"):
            if field in message and not isinstance(message[field], (str, type(None))):
                raise InvalidRequest("invalid provider reasoning metadata")
    max_tokens = raw.get("max_tokens", 1024)
    if type(max_tokens) is not int or not 1 <= max_tokens <= 8192:
        raise InvalidRequest("max_tokens must be 1..8192")
    if "temperature" in raw and (isinstance(raw["temperature"], bool) or
                                 not isinstance(raw["temperature"], (int, float)) or
                                 not 0 <= raw["temperature"] <= 2):
        raise InvalidRequest("temperature must be 0..2")
    if "tools" in raw and (not isinstance(raw["tools"], list) or len(raw["tools"]) > 32):
        raise InvalidRequest("tools must contain no more than 32 definitions")
    if provider == "openrouter":
        # Provider-executed server tools can incur separate fees, even with a
        # free text model. Only relay inert client function definitions.
        for tool in raw.get("tools", []):
            if (not isinstance(tool, dict) or tool.get("type") != "function"
                    or not isinstance(tool.get("function"), dict)):
                raise InvalidRequest("OpenRouter supports client function proposals only")
        choice = raw.get("tool_choice")
        if choice not in (None, "none", "auto", "required") and not (
                isinstance(choice, dict) and choice.get("type") == "function"
                and isinstance(choice.get("function"), dict)):
            raise InvalidRequest("unsupported OpenRouter tool choice")
    if type(raw.get("stream", False)) is not bool:
        raise InvalidRequest("stream must be boolean")
    effort = raw.get("reasoning_effort", "auto")
    if not isinstance(effort, str) or effort not in {
            "auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"}:
        raise InvalidRequest("invalid reasoning_effort")
    session_id = raw.get("session_id")
    if provider == "command-code":
        if "session_id" in raw:
            command_code_session_id(session_id)
    elif session_id is not None and (not isinstance(session_id, str) or
                                     not re.fullmatch(r"[A-Za-z0-9_.:-]{1,180}", session_id)):
        raise InvalidRequest("invalid session_id")
    try:
        encoded = json.dumps(raw, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise InvalidRequest("invalid chat JSON") from None
    if len(encoded) > MAX_REQUEST_BYTES:
        raise InvalidRequest("chat payload exceeds 256 kB")
    return raw


def _anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system, converted = [], []
    for msg in messages:
        role = msg["role"]
        if role in {"system", "developer"}:
            if not isinstance(msg.get("content"), str):
                raise InvalidRequest("Anthropic system messages must be strings")
            system.append(msg["content"])
        elif role == "tool":
            call_id = msg.get("tool_call_id")
            if not isinstance(call_id, str):
                raise InvalidRequest("Anthropic tool results need tool_call_id")
            converted.append({"role": "user", "content": [{
                "type": "tool_result", "tool_use_id": call_id,
                "content": str(msg.get("content") or "")}]})
        elif role in {"user", "assistant"}:
            content = msg.get("content") or ""
            if not isinstance(content, str):
                raise InvalidRequest("Anthropic adapter currently needs text content")
            blocks = [{"type": "text", "text": content}] if content else []
            for call in msg.get("tool_calls", []):
                func = call.get("function") or {}
                try:
                    args = json.loads(func.get("arguments", "{}"))
                except (TypeError, ValueError):
                    raise InvalidRequest("invalid tool arguments") from None
                blocks.append({"type": "tool_use", "id": call["id"],
                               "name": func["name"], "input": args})
            converted.append({"role": role, "content": blocks if blocks else ""})
    return "\n\n".join(system), converted


def _gemini_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system, contents = [], []
    tool_names = {}
    for msg in messages:
        role = msg["role"]
        if role in {"system", "developer"}:
            if not isinstance(msg.get("content"), str):
                raise InvalidRequest("Gemini system messages must be strings")
            system.append(msg["content"])
            continue
        if role == "tool":
            name = msg.get("name") or tool_names.get(msg.get("tool_call_id"))
            if not isinstance(name, str) or not name:
                raise InvalidRequest("Gemini tool result needs name or preceding tool_call_id")
            contents.append({"role": "user", "parts": [{
                "functionResponse": {"name": name,
                                     "response": {"result": msg.get("content") or ""}}}]})
            continue
        if not isinstance(msg.get("content"), (str, type(None))):
            raise InvalidRequest("Gemini adapter currently needs text content")
        parts = [{"text": msg["content"]}] if msg.get("content") else []
        for call in msg.get("tool_calls", []):
            func = call.get("function") or {}
            if call.get("id") and func.get("name"):
                tool_names[call["id"]] = func["name"]
            try:
                args = json.loads(func.get("arguments", "{}"))
            except (TypeError, ValueError):
                raise InvalidRequest("invalid tool arguments") from None
            parts.append({"functionCall": {"name": func.get("name"), "args": args}})
        contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    return "\n\n".join(system), contents


def _map_reasoning_effort(provider_id: str, model_id: str, requested: str,
                          model_capabilities: dict | None) -> str | bool:
    detail = (model_capabilities or {}).get("reasoning_effort")
    levels = detail.get("supported_levels") if isinstance(detail, dict) else None
    if provider_id == "deepseek" and model_id in {"deepseek-flash", "deepseek-v4-pro"}:
        # These model IDs are explicitly documented by DeepSeek's current model
        # catalog, even when a prior catalog request has not populated the cache.
        levels = ["none", "low", "high", "max"]
    if not isinstance(levels, list) or not (detail and detail.get("verified") is True) and provider_id != "deepseek":
        raise InvalidRequest("this model has no verified reasoning-effort capability")
    if requested in levels:
        if provider_id in {"ollama-local", "ollama-cloud"} and requested == "none":
            controls = (model_capabilities or {}).get("thinking_controls")
            values = controls.get("values") if isinstance(controls, dict) else []
            return False if isinstance(values, list) and False in values else requested
        return requested
    if provider_id == "deepseek":
        aliases = {"minimal": "low", "medium": "high", "xhigh": "high"}
        mapped = aliases.get(requested)
        if mapped in levels:
            return mapped
    if provider_id in {"ollama-local", "ollama-cloud"}:
        if requested == "minimal" and "low" in levels:
            return "low"
        if requested == "xhigh":
            for candidate in ("xhigh", "max", "high"):
                if candidate in levels:
                    return candidate
    raise InvalidRequest("reasoning_effort is not supported by this model")


def _build_request(raw: dict, stream: bool, *,
                   model_capabilities: dict | None = None) -> tuple[str, str, dict, dict, str]:
    provider = get_provider(raw["provider"])
    if provider.protocol == "copilot-cli":
        raise InvalidRequest("Copilot CLI requests use the isolated CLI adapter")
    if provider.protocol == "catalog-only":
        raise InvalidRequest("this provider's models require a selected native protocol")
    model, proto = raw["model"], provider.protocol
    region = raw.get("region")
    if region is not None and not isinstance(region, str):
        raise InvalidRequest("region must be a string")
    base = provider.endpoint(region).rstrip("/")
    key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
    if provider.auth != "none" and not key:
        raise MissingCredential("configure " + provider.key_env + " before calling " + provider.id)
    headers = credential_headers(provider, key)
    if provider.id == "opencode-go":
        session_id = raw.get("session_id")
        if not session_id:
            raise InvalidRequest("OpenCode Go requires a stable session_id")
        headers["x-opencode-session"] = session_id
    elif provider.id == "command-code":
        if base != "https://api.commandcode.ai/provider/v1":
            raise InvalidRequest("Command Code requires its official Provider API endpoint")
        headers["CommandCode-Session-Id"] = (command_code_session_id(raw["session_id"])
                                            if "session_id" in raw else str(uuid.uuid4()))
    messages = raw["messages"]
    maximum = raw.get("max_tokens", 1024)
    effort = raw.get("reasoning_effort", "auto")
    if effort != "auto" and proto not in {"openai", "ollama"}:
        raise InvalidRequest("this protocol does not support a verified reasoning-effort mapping")
    if proto == "openai":
        url = base + "/chat/completions"
        body = {"model": model, "messages": messages, "stream": stream}
        if "max_tokens" in raw:
            body["max_tokens"] = maximum
        if "temperature" in raw:
            body["temperature"] = raw["temperature"]
        if "tools" in raw:
            body["tools"] = raw["tools"]
        if "tool_choice" in raw:
            body["tool_choice"] = raw["tool_choice"]
        if stream:
            body["stream_options"] = {"include_usage": True}
        if effort != "auto":
            mapped = _map_reasoning_effort(provider.id, model, effort, model_capabilities)
            body["reasoning_effort"] = mapped
            if provider.id in {"deepseek", "volcengine-ark"}:
                body["thinking"] = {"type": "disabled" if mapped in {"none", "minimal"} else "enabled"}
    elif proto == "anthropic":
        url = base + "/messages"
        system, converted = _anthropic_messages(messages)
        body = {"model": model, "messages": converted, "max_tokens": maximum, "stream": stream}
        if system:
            body["system"] = system
        if "temperature" in raw:
            body["temperature"] = raw["temperature"]
        if "tools" in raw:
            body["tools"] = [
                {"name": t["function"]["name"],
                 "description": t["function"].get("description", ""),
                 "input_schema": t["function"].get("parameters", {"type": "object", "properties": {}})}
                for t in raw["tools"]]
    elif proto == "gemini":
        suffix = ":streamGenerateContent?alt=sse" if stream else ":generateContent"
        url = base + "/models/" + quote(model.removeprefix("models/"), safe="") + suffix
        system, contents = _gemini_messages(messages)
        body = {"contents": contents, "generationConfig": {"maxOutputTokens": maximum}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if "temperature" in raw:
            body["generationConfig"]["temperature"] = raw["temperature"]
        if "tools" in raw:
            body["tools"] = [{"functionDeclarations": [
                {"name": t["function"]["name"], "description": t["function"].get("description", ""),
                 "parameters": t["function"].get("parameters", {"type": "object", "properties": {}})}
                for t in raw["tools"]]}]
    elif proto == "ollama":
        url = base + "/api/chat"
        body = {"model": model, "messages": messages, "stream": stream,
                "options": {"num_predict": maximum}}
        if "temperature" in raw:
            body["options"]["temperature"] = raw["temperature"]
        if "tools" in raw:
            body["tools"] = raw["tools"]
        if effort != "auto":
            body["think"] = _map_reasoning_effort(
                provider.id, model, effort, model_capabilities)
    else:
        raise InvalidRequest("unsupported provider protocol")
    return url, proto, headers, body, model


def _gemini_evidence(data: dict) -> dict:
    """Per-response evidence only. Never infer missing fields or a billing route."""
    evidence = {}
    version = data.get("modelVersion")
    if isinstance(version, str) and re.fullmatch(r"[a-zA-Z0-9._:/+-]{1,180}", version):
        evidence["modelVersion"] = version
    usage = data.get("usageMetadata")
    if isinstance(usage, dict):
        for name in ("promptTokenCount", "cachedContentTokenCount", "candidatesTokenCount",
                     "thoughtsTokenCount", "toolUsePromptTokenCount", "totalTokenCount"):
            value = usage.get(name)
            if type(value) is int and 0 <= value < 2**31:
                evidence[name] = value
    return {"gemini_metadata": evidence} if evidence else {}


def _normalized(provider: str, model: str, proto: str, data: dict) -> dict:
    finish = "stop"
    calls = []
    content = ""
    opaque = {}
    evidence = {}
    if proto == "openai":
        choices = data.get("choices") or []
        choice = choices[0] if choices else {}
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        calls = msg.get("tool_calls") or []
        for field in ("reasoning_content", "encrypted_content", "refusal"):
            if field in msg:
                opaque[field] = msg[field]
        finish = choice.get("finish_reason") or "stop"
        usage = data.get("usage") or {}
        inp, out = usage.get("prompt_tokens"), usage.get("completion_tokens")
    elif proto == "anthropic":
        for part in data.get("content") or []:
            if part.get("type") == "text":
                content += part.get("text") or ""
            elif part.get("type") == "tool_use":
                calls.append({"id": part.get("id"), "type": "function",
                              "function": {"name": part.get("name"),
                                           "arguments": json.dumps(part.get("input") or {})}})
        finish = {"end_turn": "stop", "tool_use": "tool_calls", "max_tokens": "length"}.get(
            data.get("stop_reason"), "stop")
        inp = (data.get("usage") or {}).get("input_tokens")
        out = (data.get("usage") or {}).get("output_tokens")
    elif proto == "gemini":
        choices = data.get("candidates") or []
        choice = choices[0] if choices else {}
        for part in (choice.get("content") or {}).get("parts") or []:
            content += part.get("text") or ""
            if part.get("functionCall"):
                fn = part["functionCall"]
                calls.append({"id": "call_" + uuid.uuid4().hex[:12], "type": "function",
                              "function": {"name": fn.get("name"),
                                           "arguments": json.dumps(fn.get("args") or {})}})
        finish = "length" if choice.get("finishReason") == "MAX_TOKENS" else "stop"
        evidence = _gemini_evidence(data)
        usage = evidence.get("gemini_metadata", {})
        inp, out = usage.get("promptTokenCount"), usage.get("candidatesTokenCount")
    elif proto == "ollama":
        msg = data.get("message") or {}
        content, calls = msg.get("content") or "", msg.get("tool_calls") or []
        inp, out = data.get("prompt_eval_count"), data.get("eval_count")
    else:
        raise InvalidRequest("unsupported response protocol")
    message = {"role": "assistant", "content": content, "tool_calls": calls, **opaque}
    return {**evidence,
            "id": data.get("id") or "chatcmpl-" + uuid.uuid4().hex,
            "object": "chat.completion", "provider": provider, "model": model,
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if calls and finish == "stop" else finish}],
            "usage": {"prompt_tokens": inp, "completion_tokens": out,
                      "total_tokens": inp + out if isinstance(inp, int) and isinstance(out, int) else None,
                      "known": isinstance(inp, int) and isinstance(out, int)}}


def _stream_objects(proto: str, response, *, capture=None):
    """Yield normalized deltas and usage from upstream SSE or NDJSON."""
    last_version = None
    received = 0
    event_lines = []
    while True:
        line = response.readline(131073)
        if not line:
            break
        received += len(line)
        if received > MAX_STREAM_BYTES or len(line) > 131072:
            raise ProviderUnavailable("stream exceeds size limit")
        line = line.decode("utf-8", errors="replace").strip()
        if proto == "ollama":
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            msg = obj.get("message") or {}
            if msg.get("content"):
                yield {"delta": {"content": msg["content"]}}
            if msg.get("tool_calls"):
                yield {"delta": {"tool_calls": msg["tool_calls"]}}
            if obj.get("done"):
                yield {"usage": {"prompt_tokens": obj.get("prompt_eval_count"),
                                 "completion_tokens": obj.get("eval_count")}}
            continue
        if line.startswith("data:"):
            event_lines.append(line[5:].strip())
        if line and not line.startswith("data:"):
            continue
        if not event_lines:
            continue
        payload = "\n".join(event_lines)
        event_lines = []
        if capture is not None:
            capture.receive(payload, stream=True)
        if payload == "[DONE]":
            break
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if proto == "openai":
            for choice in obj.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta:
                    yield {"delta": delta}
                if choice.get("finish_reason"):
                    yield {"finish_reason": choice["finish_reason"]}
            if obj.get("usage"):
                usage = obj["usage"]
                yield {"usage": {"prompt_tokens": usage.get("prompt_tokens"),
                                 "completion_tokens": usage.get("completion_tokens")}}
        elif proto == "anthropic":
            kind = obj.get("type")
            if kind == "content_block_delta":
                delta = obj.get("delta") or {}
                if delta.get("type") == "text_delta":
                    yield {"delta": {"content": delta.get("text") or ""}}
                if delta.get("type") == "input_json_delta":
                    yield {"delta": {"tool_calls": [{"index": obj.get("index", 0),
                        "function": {"arguments": delta.get("partial_json") or ""}}]}}
            elif kind == "content_block_start":
                block = obj.get("content_block") or {}
                if block.get("type") == "tool_use":
                    yield {"delta": {"tool_calls": [{"index": obj.get("index", 0),
                        "id": block.get("id"), "type": "function",
                        "function": {"name": block.get("name"), "arguments": ""}}]}}
            elif kind == "message_start":
                u = (obj.get("message") or {}).get("usage") or {}
                yield {"usage": {"prompt_tokens": u.get("input_tokens"), "completion_tokens": None}}
            elif kind == "message_delta":
                u = obj.get("usage") or {}
                yield {"usage": {"prompt_tokens": None, "completion_tokens": u.get("output_tokens")}}
        elif proto == "gemini":
            for candidate in obj.get("candidates") or []:
                for part in (candidate.get("content") or {}).get("parts") or []:
                    if part.get("text"):
                        yield {"delta": {"content": part["text"]}}
                    if part.get("functionCall"):
                        yield {"delta": {"tool_calls": [{"index": 0, "type": "function",
                            "function": {"name": part["functionCall"].get("name"),
                                         "arguments": json.dumps(part["functionCall"].get("args") or {})}}]}}
            evidence = _gemini_evidence(obj)
            u = evidence.get("gemini_metadata", {})
            version = u.get("modelVersion")
            if obj.get("usageMetadata"):
                yield {**evidence, "usage": {"prompt_tokens": u.get("promptTokenCount"),
                                            "completion_tokens": u.get("candidatesTokenCount")}}
            elif version and version != last_version:
                yield evidence
            if version:
                last_version = version
    # Consume a final SSE event with no blank-line terminator.
    if event_lines:
        try:
            obj = json.loads("\n".join(event_lines))
            if proto == "openai" and obj.get("usage"):
                yield {"usage": {"prompt_tokens": obj["usage"].get("prompt_tokens"),
                                 "completion_tokens": obj["usage"].get("completion_tokens")}}
        except ValueError:
            pass


class ChatGateway:
    def __init__(self, store: Store, transport: Transport | None = None, *,
                 timeout=60, daily_limit=0, free_cloud_daily_limit=20,
                 copilot_cli: CopilotCLIAdapter | None = None,
                 agy_cli: AgyCLIAdapter | None = None, command_code_enabled=False,
                 capture_openrouter_usage=False):
        self._capture = capture_openrouter_usage
        self.store, self.transport, self.timeout = store, transport or Transport(), timeout
        self.daily_limit = daily_limit  # zero disables ordinary billable cloud requests
        self.free_cloud_daily_limit = free_cloud_daily_limit
        self.command_code_enabled = command_code_enabled
        self.models = ModelCatalog(store, self.transport, timeout=min(timeout, 20))
        self.copilot_cli = copilot_cli or CopilotCLIAdapter(timeout=timeout)
        self.agy_cli = agy_cli or AgyCLIAdapter(timeout=timeout)

    def _prepare(self, data: dict, *, tenant: str = "local", exact_local=False) -> dict:
        if not isinstance(data, dict):
            raise InvalidRequest("chat request must be an object")
        provider, model = data.get("provider", "auto"), data.get("model", "auto")
        validation_data = {**data, "provider": provider, "model": "auto" if model is None else model}
        raw = validate_chat(validation_data)
        if provider == "auto":
            if model not in ("auto", None):
                raise InvalidRequest("auto provider requires auto model selection")
            chosen_provider, chosen_model = choose_free_model(
                self.transport, timeout=min(self.timeout, 4), store=self.store, tenant=tenant)
            raw = {**raw, "provider": chosen_provider, "model": chosen_model}
        elif provider in LOCAL_PROVIDERS and model in ("auto", None):
            chosen_provider, chosen_model = choose_free_model(
                self.transport, preferred_provider=provider,
                timeout=min(self.timeout, 4), store=self.store, tenant=tenant)
            raw = {**raw, "provider": chosen_provider, "model": chosen_model}
        provider_profile = get_provider(raw["provider"])
        if provider_profile.id == "command-code" and not self.command_code_enabled:
            raise InvalidRequest("Command Code chat is opt-in (AI_CORE_ENABLE_COMMAND_CODE=1)")
        if provider_profile.protocol == "agy-cli":
            validate_agy_request(raw)
            model_id = raw["model"]
            if raw.get("region") not in (None, "global"):
                raise InvalidRequest("Antigravity CLI supports only the global region")
            effort = raw.get("reasoning_effort", "auto")
            if effort != "auto":
                model_meta = self.models.cached_model("agy", model_id, tenant=tenant)
                detail = ((model_meta or {}).get("capabilities") or {}).get("reasoning_effort") or {}
                levels = detail.get("supported_levels", [])
                if detail.get("verified") is not True or effort not in levels:
                    raise InvalidRequest("this agy model has no cached, verified support for the requested reasoning effort; list agy models first")
        if raw["provider"] in LOCAL_PROVIDERS:
            catalog = self.models.list(raw["provider"], tenant=tenant, refresh=exact_local)
            found = next((item for item in catalog["models"] if item["id"] == raw["model"]), None)
            if (not exact_local and found is None and raw["provider"] == "ollama-local"
                    and ":" not in raw["model"]):
                latest_id = raw["model"] + ":latest"
                candidate = next((item for item in catalog["models"]
                                  if item["id"] == latest_id), None)
                # Preserve Ollama's documented omitted-tag convention only when
                # the exact latest tag is a local model. Never infer a cloud proxy.
                if candidate and not (candidate.get("capabilities") or {}).get("metered_proxy"):
                    found = candidate
                    raw = {**raw, "model": latest_id}
            if not found:
                raise InvalidRequest("select an exact model listed by the local provider")
            raw["_metered_proxy"] = bool((found.get("capabilities") or {}).get("metered_proxy"))
        return validate_chat(raw)

    def _reserve(self, tenant: str, provider: str, model: str, *, metered_proxy=False):
        if local_is_unmetered(provider, model) and not metered_proxy:
            return None
        if free_cloud_route(provider, model):
            return self.store.reserve("llm:free", tenant, self.free_cloud_daily_limit)
        return self.store.reserve("llm:global", tenant, self.daily_limit)

    def chat(self, data: dict, *, tenant: str = "local", exact_local=False) -> dict:
        raw = self._prepare(data, tenant=tenant, exact_local=exact_local)
        if exact_local and (raw.get("_metered_proxy") or
                            not local_is_unmetered(raw["provider"], raw["model"])):
            raise InvalidRequest("profile requires an unmetered local model")
        provider = raw["provider"]
        model = raw["model"]
        provider_profile = get_provider(provider)
        if provider_profile.protocol in {"copilot-cli", "agy-cli"}:
            ticket = self._reserve(tenant, provider, model)
            usage = None
            status = "failed"
            try:
                cli = self.agy_cli if provider_profile.protocol == "agy-cli" else self.copilot_cli
                result = cli.chat(raw)
                usage = result["usage"]
                status = "success"
                return result
            finally:
                if ticket is not None:
                    self.store.finish(ticket, status)
                self.store.record_llm(tenant, provider, model,
                                      usage.get("prompt_tokens") if usage else None,
                                      usage.get("completion_tokens") if usage else None)
        region = raw.get("region")
        model_meta = self.models.cached_model(provider, model, tenant=tenant, region=region)
        if (provider_profile.protocol == "ollama" and raw.get("reasoning_effort", "auto") != "auto"):
            model_meta = self.models.model_capabilities(
                provider, model, tenant=tenant, region=region, discover=True) or model_meta
        url, proto, headers, body, model = _build_request(
            raw, stream=False, model_capabilities=(model_meta or {}).get("capabilities"))
        ticket = self._reserve(tenant, provider, model,
                               metered_proxy=raw.get("_metered_proxy", False))
        usage = None
        status = "failed"
        capture = router_usage.begin(self._capture, self.store, tenant, ticket, provider, model, raw.get("region"))
        try:
            send = self.transport.request_json
            # Preserve the injection contract for custom transports. Only our
            # own decoder can supply raw JSON before numeric precision is lost.
            options = {}
            if capture and getattr(send, "__func__", None) is Transport.request_json:
                options["observe_json"] = capture.receive
            payload = send("POST", url, headers=headers, body=body, timeout=self.timeout, **options)
            if capture and not options:
                capture.receive(payload)
            out = _normalized(provider, model, proto, payload)
            usage = out["usage"]
            status = "success"
            return out
        finally:
            if capture:
                capture.finish(status)
            if ticket is not None:
                self.store.finish(ticket, status)
            self.store.record_llm(tenant, provider, model,
                                  usage.get("prompt_tokens") if usage else None,
                                  usage.get("completion_tokens") if usage else None)

    def stream(self, data: dict, *, tenant: str = "local"):
        raw = self._prepare({**data, "stream": True}, tenant=tenant)
        provider = raw["provider"]
        protocol = get_provider(provider).protocol
        if protocol in {"copilot-cli", "agy-cli"}:
            name = "Antigravity CLI" if protocol == "agy-cli" else "GitHub Copilot CLI"
            raise InvalidRequest(name + " does not provide gateway streaming")
        model = raw["model"]
        model_meta = self.models.cached_model(provider, model, tenant=tenant, region=raw.get("region"))
        if (get_provider(provider).protocol == "ollama" and
                raw.get("reasoning_effort", "auto") != "auto"):
            model_meta = self.models.model_capabilities(
                provider, model, tenant=tenant, region=raw.get("region"), discover=True) or model_meta
        url, proto, headers, body, model = _build_request(
            raw, stream=True, model_capabilities=(model_meta or {}).get("capabilities"))
        reply_id = "chatcmpl-" + uuid.uuid4().hex
        counts = {"prompt_tokens": None, "completion_tokens": None}
        def generate():
            ticket = self._reserve(tenant, provider, model,
                                   metered_proxy=raw.get("_metered_proxy", False))
            status = "failed"
            capture = router_usage.begin(self._capture, self.store, tenant, ticket, provider, model, raw.get("region"))
            try:
                with self.transport.open("POST", url, headers=headers, body=body, timeout=self.timeout) as response:
                    yield {"id": reply_id, "object": "chat.completion.chunk",
                           "provider": provider, "model": model,
                           "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}
                    for event in _stream_objects(proto, response, capture=capture):
                        if event.get("usage") or "gemini_metadata" in event:
                            for k, v in event.get("usage", {}).items():
                                if isinstance(v, int):
                                    counts[k] = v
                            if "usage" in event:
                                event["usage"] = dict(counts)
                            yield {"id": reply_id, "object": "chat.completion.chunk",
                                   "provider": provider, "model": model,
                                   "choices": [], **event}
                        else:
                            yield {"id": reply_id, "object": "chat.completion.chunk",
                                   "provider": provider, "model": model,
                                   "choices": [{"index": 0,
                                               "delta": event.get("delta", {}),
                                               "finish_reason": event.get("finish_reason")}]}
                    status = "success"
            except GeneratorExit:
                if capture:
                    capture.finish("cancelled", stream=True)
                    capture = None
                raise
            finally:
                if capture:
                    capture.finish(status, stream=True)
                if ticket is not None:
                    self.store.finish(ticket, status)
                self.store.record_llm(tenant, provider, model,
                                      counts["prompt_tokens"], counts["completion_tokens"])
        return generate()
