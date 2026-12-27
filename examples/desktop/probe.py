"""Optional Linux fixture. Run from the disposable build directory with port 11434 free."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import statistics
import subprocess
import tempfile
import threading
import time


class Ollama(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        assert self.path == "/api/tags"
        self.server.gets += 1
        self.send({"models": [] if self.server.mode == "missing" else [{"name": "fixture:latest"}]})

    def do_POST(self):
        assert self.path == "/api/chat" and "Authorization" not in self.headers
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "fixture:latest" and body["stream"] is False
        assert body["messages"][-1]["content"] == PROMPT
        self.server.posts += 1
        if self.server.mode == "slow":
            self.server.started.set()
            time.sleep(2)
            return
        self.send({"model": body["model"], "done": True, "prompt_eval_count": 2, "eval_count": 3,
                   "message": {"role": "assistant", "content": "fixture"}})


PROMPT = "demo 你好 $(false)"
NODE = shutil.which("node")
PROJECT = ["--project", "demo"]
HOST = """
import {invoke} from './capsule-node.mjs';
import {readFileSync} from 'node:fs';
const [cli, file] = process.argv.slice(1);
process.env.AI_CORE_STATE_DB = ':memory:'; // The binding must override inherited state.
const value = await invoke(cli, file, 'demo', 'host', readFileSync(0, 'utf8'), process.cwd());
process.stdout.write(JSON.stringify(value));
"""


def rss(pid, cli, home):
    # Sum same-group worker and bootloader RSS during one blocked request.
    pages = 0
    bundled = False
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if os.getpgid(int(proc.name)) != pid:
                continue
        except ProcessLookupError:
            continue
        pages += int((proc / "statm").read_text().split()[1])
        if cli.name == "local-chat":
            assert (proc / "exe").resolve() == cli
            for line in (proc / "maps").read_text().splitlines():
                if "/libpython" in line:
                    assert str(cli.parent / "_internal") in line or str(home / "_MEI") in line
                    bundled = True
    assert pages and (cli.name != "local-chat" or bundled)
    return pages * os.sysconf("SC_PAGE_SIZE")


def run(cli, home, server):
    env = dict(PATH="", HOME=str(home), TMPDIR=str(home), LANG="C.UTF-8",
               AI_CORE_STATE_DB=str(home / "state.db"))
    recipe = home / "private.json"
    server.mode = "ready"
    server.gets = server.posts = 0

    def call(*args, code=0, node=False):
        cmd = [NODE, "--input-type=module", "-e", HOST, cli, recipe] if node else [cli, *args]
        result = subprocess.run(cmd, input=PROMPT.encode(), cwd=home, env=env,
                                capture_output=True, timeout=15)
        assert result.returncode == code, (cli.name, result.returncode, server.gets, server.posts)
        return json.loads(result.stdout)

    def invoke(job):
        return ["capsule", "invoke", recipe, *PROJECT, "--request-id", job, "--prompt-stdin"]

    start = time.perf_counter()
    recipe.write_text(json.dumps(call("capsule", "example", "--model", "fixture:latest",
                                      "--max-output", "4")), encoding="utf8")
    first = time.perf_counter() - start
    if cli.name == "local-chat":
        denied = subprocess.run([cli, "providers"], env=env, cwd=home, capture_output=True, timeout=15)
        assert denied.returncode == 2 and not denied.stdout
    assert call("capsule", "doctor", recipe)["requests"] == 0 and not (home / "state.db").exists()
    call("budget", "configure", *PROJECT, "--model", "fixture:latest", "--max-output", "4",
         "--ceiling", "100")
    assert not server.gets and not server.posts
    times = []
    for i in range(11):
        start = time.perf_counter()
        result = call(*invoke(f"run-{i}"))
        times.append(time.perf_counter() - start)
        assert result["output"] == "fixture" and result["receipt"]["settled_units"] == 4
    assert call(*invoke("run-0"), code=2)["receipt"]["status"] == "duplicate"
    assert server.gets == server.posts == 11
    shutil.copyfile(Path(__file__).resolve().parents[1] / "capsule-node.mjs", home / "capsule-node.mjs")
    assert call(node=True)["receipt"]["status"] == "completed"
    assert call(node=True)["receipt"]["status"] == "duplicate"
    assert server.gets == server.posts == 12
    server.mode = "slow"
    timeout = call(*invoke("slow"), "--timeout", "1", code=2)["receipt"]
    assert timeout["status"] in ("deadline", "unresolved") and timeout["budget_state"] == "held", timeout
    assert not list(home.glob("_MEI*"))
    for job, sig in (("interrupt", signal.SIGINT), ("stop", signal.SIGKILL)):
        server.started.clear()
        with subprocess.Popen([cli, *invoke(job)], cwd=home, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as proc:
            proc.stdin.write(PROMPT.encode())
            proc.stdin.close()
            try:
                assert server.started.wait(10)
                resident = rss(proc.pid, cli, home)
                os.killpg(proc.pid, sig)
                proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)
            if sig == signal.SIGINT:
                assert proc.returncode == 2, proc.returncode
                cancelled = json.load(proc.stdout)["receipt"]
                assert cancelled["status"] == "cancelled" and cancelled["budget_state"] == "held"
                assert not list(home.glob("_MEI*"))
            else:
                assert proc.returncode == -signal.SIGKILL
    leftovers = list(home.glob("_MEI*"))
    audit = call("budget", "audit", *PROJECT)
    assert audit["used"] == 48 and audit["held"] == 15
    assert call(*invoke("stop"), code=2)["receipt"]["status"] == "duplicate"
    server.mode = "missing"
    assert call(*invoke("missing"), code=2)["receipt"]["status"] == "local_preflight_failed"
    assert server.gets == 16 and server.posts == 15
    final = call("budget", "audit", *PROJECT)
    assert final["held"] == 15 and final["used"] == 48
    assert PROMPT.encode() not in (home / "state.db").read_bytes()
    print(cli.name, "first example / first invoke / next ten median (ms)",
          *(round(t * 1000) for t in (first, times[0], statistics.median(times[1:]))),
          "blocked RSS MiB", round(resident / 2**20, 1), "timeout", timeout["status"],
          "kill leftovers", len(leftovers), "GET/POST", server.gets, server.posts, flush=True)


if __name__ == "__main__":
    if not __debug__ or not NODE:
        raise SystemExit("Use normal Python with Node installed")
    with ThreadingHTTPServer(("127.0.0.1", 11434), Ollama) as server:
        server.started = threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for name in ("installed/bin/ai-core", "onedir/local-chat/local-chat", "onefile/local-chat"):
                with tempfile.TemporaryDirectory() as root:
                    print(name, flush=True)
                    run(Path.cwd() / name, Path(root), server)
        finally:
            server.shutdown()
