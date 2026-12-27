# From an empty project to one call

These are separate entry points. See the [decision record](ADR-CAPSULE.md)
for the risks behind the tests. All timings below are single Linux fixture runs
against the v1.14.1 candidate wheel with Python 3.12 and Node 24.24.0. They
include process startup and exclude installation. No live inference, billing
or developer adoption measurement is involved.

## Trusted local Python, CLI or Node

Follow [the Python and CLI examples](CAPSULE.md). For Node, install the wheel
in a private Python 3.11+ environment, run the first three CLI commands there
(example, doctor, budget configure), and copy [capsule-node.mjs](../examples/capsule-node.mjs)
into the host project. From that directory, use the same state database.

```js
import {invoke} from './capsule-node.mjs';
import {resolve} from 'node:path';
const cli = resolve(process.platform === 'win32' ? 'env/Scripts/ai-core.exe' : 'env/bin/ai-core');
const {receipt, output} = await invoke(cli, resolve('private.json'), 'reader', 'job-1', 'hello');
if (receipt.status !== 'completed') throw new Error(receipt.status);
// Consume output privately. Keep the receipt separate.
```

The trusted host supplies absolute paths, environment, working directory,
project and an opaque ID per logical operation. Send prompt text on stdin.
The sample uses Node built-ins and a new CLI process with no shell. Exit 2 can
carry a non-completion receipt. Missing or malformed receipts, a timeout (70 s)
or exceeding the 1 MiB buffer require inspection of the job and any budget
hold. Killing a child does not prove cancellation upstream. Never retry with
a fresh ID after an uncertain dispatch. Keep this code out of untrusted renderers.
A local Ollama installation and exact model are required for real use.
No bundled Python, standalone sidecar, mobile support or new listener is implied.

| Empty directory | Steps through first result | Time | Local model traffic |
|---|---|---:|---|
| Python | One process for example, plan, configure, invoke | 0.296 s | 1 tags GET + 1 chat POST |
| CLI | Three setup commands then invoke | 1.060 s | 1 GET + 1 POST |
| Node | Same setup then Node launches CLI | 1.101 s | 1 GET + 1 POST |

The [installed fixture](../ci/budget_smoke.py) starts a synthetic Ollama on
127.0.0.1:11434 and fails if that port is busy. It uses separate databases,
checks 4 settled virtual units and repeats the CLI and Node IDs without another
model request. Offline planning sends nothing. See [deadline, cancellation and
missing usage cases](../tests/test_capsule.py).

## Existing HTTP gateway

[Python](../ci/interop/client.py) and [TypeScript](../ci/interop/client.mts)
use the actual SDKs with the loopback service's /v1 base, a dummy gateway token,
an explicit Core provider extension and client retries disabled. The fixture
sets a positive local call limit and injects an in-memory provider transport.
No provider key or account is needed. Python took 1.385 s and Node 0.536 s for
the entire suite each. Each sent six chat POSTs and one Responses POST. Four
reached the synthetic adapter. No provider HTTP requests were sent.

- Chat Completions forwards messages, model, temperature and max_tokens.
  top_p was ignored. These clients tolerate absent fields and null token
  counts. Do not assume strict wire equivalence or treat unknown usage as zero.
- SSE tool argument fragments remain data (empty string then JSON). Wait for
  terminal state and validate before any separately authorized execution.
  The final usage chunk reported 2 input and 1 output tokens.
- Wrong token, invalid model and unsupported Responses returned 401, 422 and
  404 before dispatch. An uncertain attempt returned 503. An explicit read
  failure after one text delta surfaced as an in-band SDK error. Neither
  attempt was replayed. Bare EOF, automatic routing and arbitrary clients
  are outside this guarantee. A five-second SDK timeout gives no end-to-end
  deadline or upstream cancellation guarantee.

HTTP and MCP do not expose the private capsule guard or project hard budget.

## MCP stdio

[Installed envelopes](../ci/mcp_smoke.py) cover list_providers success and
chat with empty messages under legacy and modern metadata. v1.14.0 omitted
the required resultType on the latter modern error. v1.14.1 returns complete,
server metadata, readable content and isError=true. Legacy results keep their
shape. Invalid metadata, unknown method and unsupported version remain JSON-RPC
errors (-32602, -32601, -32022). See the [modern tools specification](https://modelcontextprotocol.io/specification/2026-07-28/server/tools).
This checks response schemas and fixtures, without negotiating a live client session.

## Reproduce on Linux

From the release checkout, point WHEEL at the absolute path of the
[verified wheel](DISTRIBUTIONS.md). Use a disposable environment without
provider credentials. SDKs and pinned public schemas are optional lab inputs.
Routine CI runs installed CLI, embedded and MCP fixtures plus [offline adapter
regressions](../tests/test_gateway_interop.py) without those inputs.

```sh
set -eu
repo="$PWD"
lab=$(mktemp -d)
cp ci/interop/client.py ci/interop/client.mts ci/interop/gateway.py "$lab/"
cd "$lab"
python -m venv env
env/bin/python -m pip install --no-index --no-deps "$WHEEL"
env/bin/python -I "$repo/ci/budget_smoke.py" "$lab/env/bin/ai-core" "$repo/examples/capsule-node.mjs"
env/bin/python -m pip install --only-binary=:all: openai==2.15.0 jsonschema==4.25.1
npm install --save-exact --ignore-scripts --no-audit --no-fund openai@6.15.0 typescript@5.9.3 @types/node@24.10.1
node_modules/.bin/tsc --strict --target es2022 --module nodenext client.mts
env/bin/python -I gateway.py
curl -fsS https://raw.githubusercontent.com/modelcontextprotocol/python-sdk/528341bdd3b0a60b68823050865b18243e6c49ac/schema/2026-07-28.json -o schema.json
curl -fsS https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/2025-11-25/schema/2025-11-25/schema.json -o legacy.json
env/bin/python -I "$repo/ci/mcp_smoke.py" "$lab/env/bin/ai-core-mcp" schema.json legacy.json
```

For optional private Linux builds, see the [desktop packaging experiment](DESKTOP.md).
