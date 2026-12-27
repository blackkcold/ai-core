"""Real installed image capsule entry points. Fail closed if interception is absent."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter


FIXTURE = """
import base64, io, json, os, sys, tempfile
from pathlib import Path

def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo'):
        raise AssertionError("network forbidden")

sys.addaudithook(guard)
from aicore.transport import Transport

def post(self, method, url, **options):
    assert method == "POST" and url == "https://api.openai.com/v1/images/generations"
    assert options["body"]["prompt"] == "reviewed fixture"
    assert options["headers"] == {"Authorization": "Bearer fake-credential"}
    with Path("attempts").open("ab") as f:
        f.write(b"x")
    if os.environ.get("FAIL_WRITE"):
        def fail(*args, **kwargs):
            raise OSError("synthetic failure")
        tempfile.NamedTemporaryFile = fail
    payload = {"data": [{"b64_json": base64.b64encode(Path("sample").read_bytes()).decode()}]}
    stream = io.BytesIO(json.dumps(payload).encode())
    stream.headers = {}
    return stream

Transport.open = post
os.environ.update(OPENAI_API_KEY="fake-credential", AI_CORE_IMAGE_DAILY_LIMIT="2")
"""

EMBED = """
from aicore import capsule
from aicore.store import Store
from contextlib import closing
import json
from pathlib import Path
recipe = capsule.image_example()
fn = {"name": "image_generate", "arguments": json.dumps({"prompt": "reviewed fixture"})}
msg = {"role": "assistant", "tool_calls": [{"id": "private", "type": "function", "function": fn}]}
reply = {"object": "chat.completion", "choices": [{"message": msg, "finish_reason": "tool_calls"}]}
req = capsule.image_proposal(recipe, reply)
assert not Path('attempts').exists()
with closing(Store('state.db')) as db:
    result = capsule.image(recipe, req, store=db, project='demo', request_id='job',
                           daily_limit=1, free_only=False,
                           confirm_paid=lambda item, plan: item == req and plan['daily_limit'] == 1)
    assert result['output'].png == Path('sample').read_bytes()
    print(json.dumps(result['receipt']))
"""


def check(root, cli, kind, png):
    env = dict(os.environ, AI_CORE_STATE_DB=str(root / "state.db"), PYTHONPATH=str(root),
               OPENAI_API_KEY="", AI_CORE_IMAGE_DAILY_LIMIT="0", PYTHONUTF8="1", FAIL_WRITE="")
    (root / "sitecustomize.py").write_text(FIXTURE, encoding="utf8")
    (root / "sample").write_bytes(png)

    def execute(*args, code=0):
        p = subprocess.run(args, cwd=root, env=env, input=b"reviewed fixture",
                           capture_output=True, timeout=20)
        assert p.returncode == code, (kind, p.returncode)
        for secret in (b"reviewed fixture", b"fake-credential", b"iVBORw0", b"private"):
            assert secret not in p.stdout + p.stderr
        return json.loads(p.stdout) if p.stdout else None

    start = perf_counter()
    if kind == "python":
        r = execute(sys.executable, "-c", EMBED)
    else:
        recipe = execute(cli, "capsule", "image-example")
        document = execute(cli, "capsule", "bundle-example") if kind == "bundle" else recipe
        (root / "recipe.json").write_text(json.dumps(document), encoding="utf-8-sig")
        plan = execute(cli, "capsule", "doctor", "recipe.json")
        if kind == "bundle":
            plan = plan["capabilities"]["image.generate"]
        assert plan["requests"] == 0 and plan["candidate"]["cost"] == "metered"
        assert not (root / "state.db").exists() and not (root / "attempts").exists()
        args = [cli, "capsule", "image", "recipe.json", "--provider", recipe["provider"],
                "--model", recipe["model"], "--project", "demo", "--reviewed-prompt-stdin", "--request-id"]
        result = execute(*args, "job", "--approve-paid")
        r = result["receipt"]
        path = root / result["output"]["file"]
        assert path.parent == root and path.name.startswith("image-") and path.read_bytes() == png
    elapsed = perf_counter() - start
    assert r["status"] == "completed" and r["requests"] == 1 and r["price"] is None
    assert (root / "attempts").read_bytes() == b"x"
    if kind in ("cli", "bundle"):
        assert execute(*args, "blocked", code=2) is None
        assert execute(*args, "job", "--approve-paid", code=2)["receipt"]["status"] == "duplicate"
        env["FAIL_WRITE"] = "1"
        failed = execute(*args, "write", "--approve-paid", code=2)
        assert failed["receipt"]["status"] == "output_failed" and failed["output"] is None
        assert execute(*args, "write", "--approve-paid", code=2)["receipt"]["status"] == "duplicate"
        assert execute(*args, "more", "--approve-paid", code=2)["receipt"]["status"] == "budget_exceeded"
        assert (root / "attempts").read_bytes() == b"xx"
    print(f"Installed image capsule {kind} first result {elapsed:.3f}s, one synthetic POST", flush=True)


if __name__ == "__main__":
    import runpy
    png = runpy.run_path(str(Path(__file__).with_name("image_smoke.py")))["fixture"]()
    for kind in ("cli", "python", "bundle"):
        with tempfile.TemporaryDirectory() as work:
            check(Path(work), sys.argv[1], kind, png)
