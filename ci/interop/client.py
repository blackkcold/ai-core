"""Only use against the synthetic fixture from gateway.py."""
import sys
import httpx
from openai import OpenAI, APIError, APIStatusError

base = f"http://127.0.0.1:{int(sys.argv[1])}/v1"
client = OpenAI(base_url=base, api_key="synthetic-gateway", max_retries=0,
                timeout=5, http_client=httpx.Client(trust_env=False))


def chat(model, stream=False, **kwargs):
    return client.chat.completions.create(
        model=model, messages=[{"role": "user", "content": "fixture"}],
        temperature=0, top_p=0.5, max_tokens=8, stream=stream,
        extra_body={"provider": "openai"}, **kwargs)


def expect_status(fn, status):
    try:
        fn()
    except APIStatusError as exc:
        assert exc.status_code == status
    else:
        raise AssertionError("expected SDK status error")


plain = chat("plain")
assert plain.choices[0].message.content == "ready"
assert plain.usage.prompt_tokens is None and plain.usage.completion_tokens is None
chunks = list(chat("tools", True))
assert [c.choices[0].delta.tool_calls[0].function.arguments for c in chunks
        if c.choices and c.choices[0].delta.tool_calls] == ["", "{}"]
assert chunks[-1].usage.completion_tokens == 1
expect_status(lambda: chat("plain", extra_headers={"Authorization": "Bearer wrong"}), 401)
expect_status(lambda: chat("bad model"), 422)
expect_status(lambda: client.responses.create(model="fixture", input="fixture"), 404)
expect_status(lambda: chat("lost"), 503)
seen = []
try:
    for chunk in chat("partial", True):
        if chunk.choices and chunk.choices[0].delta.content:
            seen.append(chunk.choices[0].delta.content)
except APIError:
    assert seen == ["first"]
else:
    raise AssertionError("expected in-band stream error")
client.close()
