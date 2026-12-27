"""Exercise the installed executables with all external providers disabled."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter


# Test-only bootstrap. Without it the host allowlist is empty. Enable the
# synthetic source only after installing both the socket guard and adapter.
FIXTURE = """
import io, json, os, sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo'):
        raise AssertionError('unexpected network')

sys.addaudithook(guard)
from aicore.transport import Transport

def send(self, method, url, **options):
    assert method == 'GET' and url.startswith('https://en.wikipedia.org/w/api.php?')
    assert parse_qs(urlsplit(url).query)['srsearch'] == ['public example']
    assert not options.get('headers') and not options.get('body')
    with Path('attempts').open('ab') as log:
        log.write(b'x')
    row = dict(pageid=42, title='Synthetic', snippet='content')
    stream = io.BytesIO(json.dumps(dict(query=dict(search=[row, row]))).encode())
    stream.headers = {}
    return stream

Transport.open = send
os.environ['AI_CORE_SEARCH_ENABLED'] = 'wikipedia'
"""

PYTHON = """
from aicore import capsule
from aicore.store import Store
from contextlib import closing
import json, os
recipe = capsule.search_example()
assert capsule.plan(recipe)['requests'] == 0
with closing(Store(os.environ['AI_CORE_STATE_DB'])) as store:
    value = capsule.search(recipe, 'public example', store=store, project='fixture',
                           request_id='one', daily_limit=1, allow_wikipedia=True)
    assert not store.llm_usage()
    print(json.dumps(value))
"""

NODE = """
import {searchWikipedia} from './capsule-node.mjs';
import {resolve} from 'node:path';
const result = await searchWikipedia(process.argv[1], resolve('recipe.json'),
                                     'fixture', 'one', 'public example', 1);
process.stdout.write(JSON.stringify(result));
"""


def check(kind, cli, root):
    env = dict(os.environ, AI_CORE_SEARCH_ENABLED="", AI_CORE_STATE_DB=str(root / "state.db"),
               PYTHONPATH=str(root), PYTHONUTF8="1")
    (root / "sitecustomize.py").write_text(FIXTURE, encoding="utf-8")

    def execute(*args, code=0):
        p = subprocess.run(args, cwd=root, env=env, input=b"public example\n",
                           capture_output=True, timeout=20)
        assert p.returncode == code, (kind, p.returncode, p.stderr[:200])
        return json.loads(p.stdout) if p.stdout else None

    start = perf_counter()
    if kind == "python":
        value = execute(sys.executable, "-c", PYTHON)
    else:
        recipe = execute(cli, "capsule", "search-example")
        if kind in ("bundle", "node"):
            recipe = execute(cli, "capsule", "bundle-example")
        (root / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8-sig")
        assert execute(cli, "capsule", "doctor", "recipe.json")["requests"] == 0
        assert not (root / "state.db").exists() and not (root / "attempts").exists()
        if kind == "node":
            (root / "capsule-node.mjs").write_bytes(Path(sys.argv[2]).read_bytes())
            value = execute("node", "--input-type=module", "-e", NODE, cli)
        else:
            args = (cli, "capsule", "search", "recipe.json", "--project", "fixture",
                    "--query-stdin", "--daily-limit", "1", "--request-id")
            assert execute(*args, "no", code=2) is None
            value = execute(*args, "one", "--allow-wikipedia")
    elapsed = perf_counter() - start
    if kind in ("cli", "bundle"):
        assert execute(*args, "one", "--allow-wikipedia", code=2)["receipt"]["status"] == "duplicate"
        assert execute(*args, "two", "--allow-wikipedia", code=2)["receipt"]["status"] == "budget_exceeded"
        assert execute(cli, "capsule", "invoke", "recipe.json", "--project", "fixture",
                       "--request-id", "private", "--prompt-stdin", code=2) is None
    r = value["receipt"]
    hit, = value["output"]["hits"]
    assert r["status"] == "completed" and r["requests"] == r["reserved_units"] == 1
    assert r["evidence_ids"] == [hit["evidence_id"]] and len(hit["sources"]) == 2
    assert hit["url"] == "https://en.wikipedia.org/?curid=42"
    assert (root / "attempts").read_bytes() == b"x"
    assert "public example" not in str(r) and "content" not in str(r)
    print(f"Installed search capsule {kind} {elapsed:.3f}s, one synthetic GET", flush=True)


if __name__ == "__main__":
    for kind in ["cli", "python", "bundle"] + (["node"] if len(sys.argv) == 3 else []):
        with tempfile.TemporaryDirectory() as tmp:
            check(kind, sys.argv[1], Path(tmp))
