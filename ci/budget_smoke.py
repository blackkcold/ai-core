"""Run installed budget commands against an isolated Ollama protocol fixture."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from time import perf_counter


class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        assert self.path == "/api/tags"
        self.server.lookups += 1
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


def check_capsules(server):
    # The optional example path opts the standalone lab into the Node check.
    kinds = ["cli", "embedded", "bundle"]
    if len(sys.argv) == 3:
        kinds.append("node")
    for kind in kinds:
        with tempfile.TemporaryDirectory() as root:
            start = perf_counter()
            previous = server.calls, server.lookups
            env = dict(os.environ, AI_CORE_STATE_DB=str(Path(root) / "demo.db"))

            def cli(*args, code=0):
                result = subprocess.run([sys.argv[1], *args], cwd=root, env=env, text=True,
                                        input="demo-input", capture_output=True, timeout=20)
                if result.returncode != code:
                    raise RuntimeError(result.stderr)
                return json.loads(result.stdout)

            if kind != "embedded":
                recipe = cli("capsule", "example", "--model", "fixture:latest", "--max-output", "4")
                if kind == "bundle":
                    bundle = cli("capsule", "bundle-example", "--model", "fixture:latest")
                    bundle["recipes"][0] = recipe
                    recipe = bundle
                Path(root, "recipe.json").write_text(json.dumps(recipe), encoding="utf-8-sig")
                plan = cli("capsule", "doctor", "recipe.json")
                if kind == "bundle":
                    plan = plan["capabilities"]["chat.private"]
                assert plan["availability"] == "unknown"
                assert not Path(root, "demo.db").exists()
                cli("budget", "configure", "--project", "demo", "--model", "fixture:latest",
                    "--ceiling", "10", "--max-output", "4")
                args = ("capsule", "invoke", "recipe.json", "--project", "demo", "--request-id",
                        "job-1", "--prompt-stdin")
                if kind == "node":
                    Path(root, "example.mjs").write_bytes(Path(sys.argv[2]).read_bytes())
                    script = """
import {invoke} from './example.mjs';
import {readFileSync} from 'node:fs';
const [cli, recipe] = process.argv.slice(1);
const value = await invoke(cli, recipe, 'demo', 'job-1', readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(value));
"""

                    def invoke():
                        cmd = ["node", "--input-type=module", "-e", script, sys.argv[1],
                               str(Path(root, "recipe.json"))]
                        return json.loads(subprocess.check_output(cmd, cwd=root, env=env,
                                                                  input=b"demo-input", timeout=20))

                    result = invoke()
                    first = perf_counter() - start
                    duplicate = invoke()
                else:
                    result = cli(*args)
                    first = perf_counter() - start
                    duplicate = cli(*args, code=2)
                assert duplicate["receipt"]["status"] == "duplicate"
            else:
                script = """
from aicore import capsule
from aicore.budget import ProjectBudget
from aicore.store import Store
from contextlib import closing
import json, os
recipe = capsule.example("fixture:latest", 4)
assert capsule.plan(recipe)["requests"] == 0
assert not os.path.exists(os.environ["AI_CORE_STATE_DB"])
with closing(Store(os.environ["AI_CORE_STATE_DB"])) as store:
    budget = ProjectBudget(store, "demo")
    budget.configure("fixture:latest", 10, 4)
    print(json.dumps(capsule.invoke(recipe, "demo-input", budget=budget, request_id="job-1")))
"""
                result = json.loads(subprocess.check_output([sys.executable, "-I", "-c", script],
                                                            cwd=root, env=env, timeout=20))
                first = perf_counter() - start
            receipt = result["receipt"]
            assert result["output"] == "fixture" and receipt["status"] == "completed"
            assert receipt["settled_units"] == 4 and receipt["attempts"] == 1
            assert cli("budget", "audit", "--project", "demo")["used"] == 4
            assert server.calls == previous[0] + 1 and server.lookups == previous[1] + 1
            print(f"Installed capsule {kind} first result {first:.3f}s, one local GET and POST", flush=True)


with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 11434), Local) as server:
    os.environ["AI_CORE_STATE_DB"] = str(Path(folder) / "test.db")
    server.calls = server.lookups = 0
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
        check_capsules(server)
    finally:
        server.shutdown()
        worker.join()
print("Installed virtual budget CLI passed")
