"""Run installed CLI profiles against a synthetic server at the registry address."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, payload):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_GET(self):
        assert self.path == "/v1/models"
        self.send({"data": [{"id": "synthetic"}]})

    def do_POST(self):
        assert self.path == "/v1/chat/completions" and "Authorization" not in self.headers
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "synthetic" and not body["stream"]
        assert body["messages"] == [{"role": "user", "content": "smoke"}]
        self.server.calls += 1
        self.send({"choices": [{"message": {"content": "fixture"}}]})


def run(*args, code=0):
    result = subprocess.run([sys.argv[1], "profile", *args], input="smoke", text=True,
                            capture_output=True, timeout=15)
    if result.returncode != code:
        raise RuntimeError(f"Unexpected profile status {result.returncode}: {result.stderr}")
    return json.loads(result.stdout) if result.stdout else result.stderr


if __name__ == "__main__":
    os.environ.update(AI_CORE_STATE_DB=str(Path.cwd() / "profile.db"),
                      HTTP_PROXY="http://127.0.0.1:1", NO_PROXY="")
    path = Path("profile.json")
    env = dict(os.environ, PATH=str(Path(sys.argv[1]).parent) + os.pathsep + os.environ["PATH"])
    if os.name == "nt":
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        command = [shell, "-NoProfile", "-NonInteractive", "-Command",
                   "$ErrorActionPreference = 'Stop'\n"
                   "ai-core profile example | Set-Content -Encoding utf8 profile.json\n"
                   "if ($LASTEXITCODE) { exit $LASTEXITCODE }\n"
                   "ai-core profile validate profile.json\nexit $LASTEXITCODE"]
    else:
        command = ["/bin/sh", "-ec",
                   "ai-core profile example > profile.json\nai-core profile validate profile.json"]
    generated = subprocess.check_output(command, env=env, timeout=30)
    assert json.loads(generated)["enabled"] is False
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    assert raw == run("example")
    print("Installed profile shell example and validation passed", command[0])
    raw.update(model="synthetic", daily_limit=1)
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert run("validate", str(path))["protocol"] == "openai"
    assert run("doctor", str(path), code=2)["problems"] == ["disabled"]
    raw["enabled"] = True
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert run("doctor", str(path))["ready"]
    # Bind before dispatch. Never contact an unrelated process if this port is busy.
    with HTTPServer(("127.0.0.1", 1234), Fixture) as server:
        server.calls = 0
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            result = run("chat", str(path), "--prompt-stdin")
            assert result["choices"][0]["message"]["content"] == "fixture"
            assert "limit" in run("chat", str(path), "--prompt", "blocked", code=2)
            assert server.calls == 1
        finally:
            server.shutdown()
            worker.join()
    assert run("doctor", str(path), code=2)["problems"] == ["budget_exhausted"]
    print("Installed profile validation, preflight, loopback and budget passed")
