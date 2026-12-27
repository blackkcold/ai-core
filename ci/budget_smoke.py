"""Run installed budget commands against an isolated Ollama protocol fixture."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        assert self.path == "/api/tags"
        self.send({"models": [{"name": "fixture:latest"}]})

    def do_POST(self):
        assert self.path == "/api/chat" and "Authorization" not in self.headers
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "fixture:latest" and body["stream"] is False
        assert body["options"] == {"num_predict": 4}
        self.server.calls += 1
        self.send({"done": True, "model": body["model"], "prompt_eval_count": 2, "eval_count": 3,
                   "message": {"role": "assistant", "content": "fixture"}})


def run(op, *args, code=0):
    result = subprocess.run([sys.argv[1], "budget", op, "--project", "demo", *args],
                            text=True, input="fixture", capture_output=True, timeout=20)
    if result.returncode != code:
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout) if result.stdout else result.stderr


with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 11434), Local) as server:
    os.environ["AI_CORE_STATE_DB"] = str(Path(folder) / "test.db")
    server.calls = 0
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        run("configure", "--model", "fixture:latest", "--ceiling", "5", "--max-output", "4")
        args = ("--max-output", "4", "--prompt-stdin")
        run("chat", "--attempt", "first", *args)
        assert run("status")["available"] == 1
        assert "already exists" in run("chat", "--attempt", "first", *args, code=2)
        assert "exhausted" in run("chat", "--attempt", "next", *args, code=2)
        assert server.calls == 1
        assert run("audit")["used"] == 4
        assert run("rebuild", "--confirmed")["rebuilt"]
        assert run("audit")["events"] == 3
        assert run("reverse", "--attempt", "first", "--confirmed")["available"] == 5
    finally:
        server.shutdown()
        worker.join()
print("Installed virtual budget CLI passed")
