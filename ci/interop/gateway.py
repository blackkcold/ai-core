"""Optional isolated SDK lab. Use loopback HTTP with an in-memory upstream."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from time import perf_counter
from unittest.mock import patch

from aicore.errors import ProviderUnavailable
from aicore.service import Service
from aicore.settings import Settings
from aicore.store import Store
from aicore.transport import Transport


class Interrupted(io.BytesIO):
    def readline(self, size=-1):
        data = super().readline(size)
        if not data:
            raise ProviderUnavailable("fixture disconnected")
        return data


class Synthetic(Transport):
    def __init__(self):
        self.calls = []

    def open(self, method, url, *, body, headers, **kwargs):
        assert method == "POST" and url == "https://api.openai.com/v1/chat/completions"
        assert headers["Authorization"] == "Bearer synthetic-upstream"
        name = body["model"]
        self.calls.append(name)
        assert body["max_tokens"] == 8 and body["temperature"] == 0
        assert body["messages"] == [{"role": "user", "content": "fixture"}]
        assert "top_p" not in body
        if name == "lost":
            raise ProviderUnavailable("fixture failed after dispatch")
        if name == "plain":
            assert not body["stream"]
            response = io.BytesIO(b'{"choices":[{"message":{"content":"ready"}}]}')
            response.headers = {}
            return response
        assert body["stream"] and body["stream_options"]["include_usage"]
        if name == "partial":
            return Interrupted(b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n')
        assert name == "tools"
        pieces = [{"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {
            "name": "inert", "arguments": ""}}]}}]},
                  {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {
                      "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]},
                  {"choices": [], "usage": {"prompt_tokens": 2, "completion_tokens": 1}}]
        return io.BytesIO(("".join("data: "+json.dumps(x)+"\n\n" for x in pieces)
                           + "data: [DONE]\n\n").encode())


def run():
    backend = Synthetic()
    store = Store()
    service = Service(Settings(port=0, token="synthetic-gateway", llm_daily_limit=8),
                      store=store, transport=backend)
    with service.serve() as server, patch.dict(os.environ, OPENAI_API_KEY="synthetic-upstream"):
        hits = []

        class Counted(server.RequestHandlerClass):
            def do_POST(self):
                hits.append(self.path)
                super().do_POST()

        server.RequestHandlerClass = Counted
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for cmd in ([sys.executable, "-I", "client.py"], ["node", "client.mjs"]):
                start = perf_counter()
                hits.clear()
                backend.calls.clear()
                subprocess.run([*cmd, str(server.server_port)], timeout=40, check=True)
                assert hits.count("/v1/chat/completions") == 6 and hits.count("/v1/responses") == 1 and len(hits) == 7, hits
                assert backend.calls == ["plain", "tools", "lost", "partial"], backend.calls
                print(Path(cmd[0]).name, "SDK suite", round(perf_counter()-start, 3),
                      "s, 7 gateway POSTs, 4 synthetic upstream attempts, 0 external HTTP calls", flush=True)
        finally:
            server.shutdown()
            thread.join()
    rows = store.llm_usage()
    assert len(rows) == 4
    for row in rows:
        assert row["calls"] == 2
        assert (row["input_tokens"], row["output_tokens"]) == (
            (4, 2) if row["model"] == "tools" else (None, None))
    store.close()


if __name__ == "__main__":
    run()
