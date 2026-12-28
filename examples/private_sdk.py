"""Optional trusted host. No server, registry changes or SDK imports during doctor."""
from datetime import datetime, timezone
import time
import uuid

from aicore import capsule
from aicore.errors import InvalidRequest


def require(ok):
    if not ok:
        raise InvalidRequest("unsupported private chat envelope")


def doctor(recipe):
    plan = capsule.plan(recipe)
    require(plan["capability"] == "chat.private")
    return {"version": "private-sdk-preview-1", "plan": plan, "requests": 0,
            "formats": ["chat-completions", "ollama-chat"], "sdk_installation": "unchecked"}


def single_user(body, recipe):
    require(type(body) is dict and body.get("model") == recipe["model"]
            and body.get("stream", False) is False)
    messages = body.get("messages")
    require(type(messages) is list and len(messages) == 1)
    msg = messages[0]
    require(type(msg) is dict and msg.keys() == {"role", "content"} and msg["role"] == "user")
    text = msg["content"]
    require(type(text) is str and text.strip() and len(text) <= 65536)
    return text


def execute(recipe, text, *, budget, intent, cancel=None, timeout=60):
    result = capsule.invoke(recipe, text, budget=budget, request_id=intent,
                            cancel=cancel, timeout=timeout)
    r = result["receipt"]
    if r["status"] not in ("completed", "partial"):
        return None, r
    usage = r["usage"]
    require(type(result["output"]) is str and r["route"]["model"] == recipe["model"]
            and r["route"]["provider"] == "ollama-local" and r["budget_state"] == "settled"
            and usage["source"] == "ollama_final"
            and all(type(usage[k]) is int and usage[k] >= 0 for k in ("input", "output")))
    return ({"role": "assistant", "content": result["output"]},
            "length" if r["status"] == "partial" else "stop", usage["input"], usage["output"]), r


def completions(recipe, body, **host):
    """OpenAI Chat Completions shape. Identity and limits come from the host."""
    doctor(recipe)
    text = single_user(body, recipe)
    require(body.keys() <= {"messages", "model", "stream", "max_completion_tokens"}
            and type(body.get("max_completion_tokens")) is int
            and body["max_completion_tokens"] == recipe["max_output"])
    value, receipt = execute(recipe, text, **host)
    if value is None:
        return None, receipt
    message, reason, inp, out = value
    return {"object": "chat.completion", "model": recipe["model"], "created": int(time.time()),
            "id": "chatcmpl-" + uuid.uuid4().hex,
            "choices": [{"index": 0, "finish_reason": reason, "message": message}],
            "usage": {"prompt_tokens": inp, "completion_tokens": out, "total_tokens": inp + out}}, receipt


def native(recipe, body, **host):
    """Ollama Chat shape. Reject options that the controlled path cannot honor."""
    doctor(recipe)
    text = single_user(body, recipe)
    opts = body.get("options")
    require(body.keys() <= {"messages", "model", "stream", "options", "tools"}
            and body.get("stream") is False and body.get("tools", []) == []
            and type(opts) is dict and opts.keys() == {"num_predict"}
            and type(opts["num_predict"]) is int and opts["num_predict"] == recipe["max_output"])
    value, receipt = execute(recipe, text, **host)
    if value is None:
        return None, receipt
    message, reason, inp, out = value
    return {"model": recipe["model"], "created_at": datetime.now(timezone.utc).isoformat(),
            "message": message, "done": True, "done_reason": reason,
            "prompt_eval_count": inp, "eval_count": out}, receipt


def sdk_chat(adapter, recipe, text, **host):
    """One synchronous, host-selected SDK call. Only Core can dispatch to Ollama."""
    import httpx
    import json

    require(adapter is completions or adapter is native)
    doctor(recipe)
    recipe = recipe.copy()
    require(type(text) is str and text.strip() and len(text) <= 65536)
    base = "http://127.0.0.1:1"
    path = "/v1/chat/completions" if adapter is completions else "/api/chat"
    receipts = []

    class LocalBridge(httpx.BaseTransport):
        def handle_request(self, request):
            require(not receipts and request.method == "POST" and str(request.url) == base + path)
            output, receipt = adapter(recipe, json.loads(request.content), **host)
            receipts.append(receipt)
            if output is None:
                # Never manufacture a completion or a token count on failure.
                return httpx.Response(409, json={"error": "inspect the local receipt"})
            return httpx.Response(200, json=output)

    transport = LocalBridge()
    messages = [{"role": "user", "content": text}]
    model, limit = recipe["model"], recipe["max_output"]
    if adapter is completions:
        from openai import OpenAI, APIStatusError
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False) as http:
            client = OpenAI(base_url=base + "/v1", api_key="unused-local", http_client=http, max_retries=0)
            try:
                value = client.chat.completions.create(model=model, messages=messages,
                                                       max_completion_tokens=limit, stream=False)
            except APIStatusError as exc:
                if exc.status_code != 409 or not receipts:
                    raise
                value = None
    else:
        from ollama import Client, ResponseError
        client = Client(host=base, headers={"Authorization": "unused-local"},
                        transport=transport, trust_env=False, follow_redirects=False)
        try:
            value = client.chat(model=model, messages=messages, stream=False, options={"num_predict": limit})
        except ResponseError as exc:
            if exc.status_code != 409 or not receipts:
                raise
            value = None
    return value, receipts[0]
