import http.client
import io
import json
import threading
import unittest
from unittest.mock import patch
from uuid import UUID

from aicore import Core, Settings, new_session_id
from aicore.errors import BudgetExceeded, InvalidRequest, MissingCredential, UpstreamError
from aicore.generator import generate_setup
from aicore.mcp import MCPServer
from aicore.service import Service
from aicore.store import Store


BASE = "https://api.commandcode.ai/provider/v1"
HEADER = "CommandCode-Session-Id"
RAW = {"provider": "command-code", "model": "deepseek/deepseek-v4-flash",
       "messages": [{"role": "user", "content": "Synthetic."}], "max_tokens": 64}


class Fixture:
    def __init__(self):
        self.calls = []
        self.fail = False

    def request_json(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.fail:
            raise UpstreamError(400)
        if method == "GET":
            return {"data": [
                {"id": RAW["model"], "supported_endpoints": ["/v1/chat/completions"]},
                {"id": "claude-only", "supported_endpoints": ["/v1/messages"]},
            ]}
        return {"choices": [{"message": {"content": "ok"}}]}

    def open(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
                          b'data: {"choices":[],"usage":{"prompt_tokens":2,"completion_tokens":1}}\n\n'
                          b'data: [DONE]\n\n')


class CommandCodeTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.transport = Fixture()
        self.settings = Settings(command_code_enabled=True, llm_daily_limit=10, port=0)
        self.core = Core(self.settings, store=self.store, transport=self.transport)
        self.enterContext(patch.dict("os.environ", {"CMD_API_KEY": "fake", "OPENCODE_API_KEY": "go-fake"}))

    def test_conversation_for_chat_stream_and_explicit_retry(self):
        session = new_session_id()
        request = {**RAW, "session_id": session}
        self.assertEqual(self.core.chat(request)["choices"][0]["message"]["content"], "ok")
        chunks = list(self.core.stream(request))
        self.assertTrue(any(chunk.get("usage", {}).get("completion_tokens") == 1 for chunk in chunks))
        self.core.chat(request)
        self.assertEqual(len(self.transport.calls), 3)
        for method, url, call in self.transport.calls:
            self.assertEqual((method, url), ("POST", BASE + "/chat/completions"))
            self.assertEqual(call["headers"][HEADER], session)
            self.assertEqual(call["headers"]["Authorization"], "Bearer fake")
            self.assertNotIn("session_id", call["body"])
            self.assertNotIn("x-opencode-session", call["headers"])
        self.assertEqual(self.transport.calls[1][2]["body"]["stream_options"], {"include_usage": True})

    def test_independent_calls_and_opencode_go_control(self):
        self.core.chat(RAW)
        self.core.chat(RAW)
        headers = [call[2]["headers"][HEADER] for call in self.transport.calls]
        self.assertNotEqual(*headers)
        for value in headers:
            self.assertEqual(UUID(value).version, 4)
        self.core.chat({**RAW, "provider": "opencode-go", "model": "fixture", "session_id": "a"})
        headers = self.transport.calls[-1][2]["headers"]
        self.assertEqual(headers["x-opencode-session"], "a")
        self.assertNotIn(HEADER, headers)

    def test_no_dispatch_for_disabled_route_zero_budget_invalid_id_or_missing_credential(self):
        for settings, error in ((Settings(llm_daily_limit=10), InvalidRequest),
                                (Settings(command_code_enabled=True), BudgetExceeded)):
            with Core(settings, store=self.store, transport=self.transport) as core:
                with self.assertRaises(error):
                    core.chat(RAW)
                with self.assertRaises(error):
                    list(core.stream(RAW))
        with self.assertRaises(InvalidRequest):
            self.core.chat({**RAW, "session_id": "invalid\nheader"})
        with patch.dict("os.environ", {"CMD_API_KEY": ""}):
            with self.assertRaises(MissingCredential):
                self.core.chat(RAW)
        self.assertEqual(self.transport.calls, [])

    def test_models_without_session_header_and_safe_upstream_error(self):
        self.assertEqual([r["id"] for r in self.core.models("command-code")["models"]], [RAW["model"]])
        method, url, call = self.transport.calls[0]
        self.assertEqual((method, url), ("GET", BASE + "/models"))
        self.assertNotIn(HEADER, call["headers"])
        self.transport.fail = True
        with self.assertRaisesRegex(UpstreamError, r"^upstream request failed \(HTTP 400\)$"):
            self.core.chat(RAW)

    def test_mcp_and_loopback_http_use_the_identical_gateway(self):
        service = Service(self.settings, self.store, transport=self.transport)
        session = new_session_id()
        request = {**RAW, "session_id": session}
        self.assertEqual(MCPServer(service).call_tool("chat", request)["model"], RAW["model"])
        server = service.serve()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=4)
            try:
                conn.request("POST", "/v1/chat/completions", json.dumps({**request, "stream": True}),
                             headers={"Content-Type": "application/json"})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(b"data: [DONE]", response.read())
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join(3)
        self.assertEqual([call[2]["headers"][HEADER] for call in self.transport.calls], [session, session])

    def test_partial_stream_error_does_not_replay(self):
        class Broken(io.BytesIO):
            def readline(self, *args):
                if self.tell() >= len(self.getvalue()):
                    raise OSError("synthetic stream interruption")
                return super().readline(*args)

        with patch.object(self.transport, "open", return_value=Broken(
            b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        )) as dispatch:
            stream = self.core.stream(RAW)
            next(stream)  # Initial assistant role chunk.
            self.assertEqual(next(stream)["choices"][0]["delta"]["content"], "partial")
            with self.assertRaises(OSError):
                next(stream)
            self.assertEqual(dispatch.call_count, 1)

    def test_native_curl_example_requires_conversation_id(self):
        code = generate_setup("command-code", mode="native", language="curl")["code"]
        self.assertIn(BASE + "/chat/completions", code)
        self.assertIn("CommandCode-Session-Id: ${COMMAND_CODE_SESSION_ID:?", code)
