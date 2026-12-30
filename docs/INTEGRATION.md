# Integration and deployment guide

## Local development

For a packaged install, [verify and install the official release wheel](DISTRIBUTIONS.md#offline-checks)
from [blackkcold/ai-core](https://github.com/blackkcold/ai-core/releases/latest).
The distribution is `blackkcold-ai-core`. The PyPI project named `ai-core` is unrelated.

For development, run these commands from the repository root with Python 3.11+:

```bash
python -m pip install -e .
ai-core providers
ai-core search-providers
ai-core serve
```

The API binds to `127.0.0.1:8765` by default. Search works without vendor credentials: general-web uses You.com's official keyless MCP evaluation profile (advertised up to 100/day); specialist public indexes cover categorized research/reference. `/healthz` only proves that the gateway process is alive.

For Docker no-key local inference, run `docker compose --profile local-llm up -d --build`. This starts an Ollama service sharing AI Core's container network namespace, plus a one-shot download of `qwen3:0.6b` (~523 MB). The profile is optional to avoid unexpected disk/RAM use. Model chat becomes ready after download.

To enable no-key local inference outside Docker, install and start Ollama, then run `ai-core setup-free` to explicitly download `qwen3:0.6b`; alternatively start LM Studio with an installed model. `ai-core chat --prompt "Hello"` auto-selects only installed local models, then an explicitly keyed `openrouter/free` if present. It never silently routes to paid models.

## Docker

```bash
cp .env.example .env
export AI_CORE_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
docker compose up -d --build
```

The container is writable only at its persisted `/data` volume and temporary paths. Docker does not automatically see host Ollama/LM Studio loopback services; for production, deploy a separately authenticated, explicitly reviewed network route rather than widening the provider registry to arbitrary addresses.

## Authentication and model call

```bash
export AI_CORE_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
curl -H "Authorization: Bearer $AI_CORE_TOKEN" http://127.0.0.1:8765/v1/free/models
curl -H "Authorization: Bearer $AI_CORE_TOKEN" http://127.0.0.1:8765/v1/providers
```

Local loopback without a configured token remains accessible to other processes on that host. Never bind a public interface without a strong token and trusted TLS reverse proxy. Use project tokens for tenant separation.

```bash
curl -X POST http://127.0.0.1:8765/v1/chat/completions \
  -H "Authorization: Bearer $AI_CORE_TOKEN" -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Hello"}]}'
```

An installed model is required for the preceding keyless chat request. Paid cloud calls require account keys and `AI_CORE_LLM_DAILY_LIMIT>0`. Cloud free-tier calls still need a provider key and may have independent rate limits.

## Searches

```bash
curl -X POST http://127.0.0.1:8765/v1/tools/web_search \
  -H "Content-Type: application/json" -H "Authorization: Bearer $AI_CORE_TOKEN" \
  -d '{"query":"machine learning","category":"research","limit":5}'
```

Categories: `general`, `research`, `news`, `developer`, `books`. Paid/API-key sources stay disabled until explicitly configured with limits. Public academic sources are metadata indexes, not a whole-web search system.

## API and MCP

OpenAPI: `/openapi.json`; stdio MCP: `ai-core-mcp`. Model tool calls are returned as inert data; a consuming application must authorize, log and execute them separately. Do not execute retrieved page content.

### Local MCP for agents

Use the verified wheel from [GitHub Releases](https://github.com/blackkcold/ai-core/releases/latest)
and the [install and checksum instructions](DISTRIBUTIONS.md). There is no
PyPI package published by this workflow. The stdio entry point is
`ai-core-mcp` (or `python -m aicore.mcp` in the same environment). No
separate HTTP service is needed.

For an MCP-compatible agent host, set its local stdio command to the absolute
Python executable in your verified AI Core virtual environment. Example
configuration for hosts using an `mcpServers` map (adapt the keys to your host):

```json
{
  "mcpServers": {
    "ai-core": {
      "command": "/absolute/path/to/venv/bin/python",
      "args": ["-m", "aicore.mcp"],
      "env": {"AI_CORE_STATE_DB": ":memory:"}
    }
  }
}
```

On Windows, use the corresponding absolute `Scripts\\python.exe` path.
The example is for inspection only: it uses an in-memory database, not a
persistent tenant quota ledger. Do not use this configuration for real
metered calls. Review the environment passed to the subprocess, and do not
inherit vendor credentials or enable paid routes before authorizing them.

**First verification, no provider request:** with the installed wheel in the
active Python environment, the following standard-library smoke check runs a
local stdio subprocess, initializes it, lists the tools and calls the static
`list_providers` tool. It does not inherit vendor API keys.

```python
import json
import os
import subprocess
import sys

env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
       if k in os.environ}
env["AI_CORE_STATE_DB"] = ":memory:"
messages = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "local-smoke", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "list_providers", "arguments": {}}},
]
result = subprocess.run(
    [sys.executable, "-B", "-m", "aicore.mcp"], env=env,
    input="\n".join(map(json.dumps, messages)) + "\n",
    capture_output=True, text=True, check=True, timeout=15,
)
replies = {reply["id"]: reply for reply in map(json.loads, result.stdout.splitlines())}
assert replies[1]["result"]["serverInfo"]["name"] == "ai-core"
assert "list_providers" in {t["name"] for t in replies[2]["result"]["tools"]}
assert replies[3]["result"]["isError"] is False
print(replies[1]["result"]["serverInfo"])
print([t["name"] for t in replies[2]["result"]["tools"]])
```

The v1.18.0 wheel was checked with this local stdio flow and returned eight
tools, 26 model Provider profiles and 19 search sources. The exact version
and configured capabilities may change; the result proves local discovery
and static inspection, not upstream availability or an inference result.

- `list_providers` is the static entry; `list_models` and
  `list_model_reference` may fetch metadata; `free_models` can check
  local/runtime readiness. Do not use the latter three as offline assertions.
- `web_search` and `web_fetch` access external sources. `chat` may
  contact a configured provider; look up the exact model, access conditions
  and approved budget first. Tool proposals in chat responses are inert.
- `generate_setup` produces client examples; review the resulting code
  before use. Image submission, budget administration and capsule execution
  are not exposed as MCP tools in v1.18.0; see the Python and CLI guides.

#### Host-specific local MCP configuration

The preceding `mcpServers` map is a generic example, not the native
configuration format of every host. Both examples below require the verified
wheel in an existing, isolated Python 3.11+ virtual environment. Replace the
placeholder with that environment's **absolute** Python executable path.
Do not copy credentials into these examples, overwrite an existing host
configuration, or add a remote URL. These are manually reviewed local
connections, not a listing in an MCP registry.

**Codex — start with a single static tool.** In a clean test profile, add a
new server section (choose an unused name) to the host's `config.toml`:

```toml
[mcp_servers.ai-core]
command = "/absolute/path/to/venv/bin/python"
args = ["-B", "-m", "aicore.mcp"]
enabled_tools = ["list_providers"]

[mcp_servers.ai-core.env]
AI_CORE_STATE_DB = ":memory:"
```

Use `codex mcp get ai-core --json` to verify stdio command, arguments and the
single-tool allowlist before opening a session. To remove this new test entry,
use `codex mcp remove ai-core`; do not delete an existing unrelated server.
The installed v1.18.0 release wheel was additionally tested with Codex
`0.172.0-alpha.2` in a temporary profile with no provider credentials and
network isolation: the native app-server MCP inventory initialized
`ai-core` v1.18.0 and exposed only `list_providers` with no catalog error.
This verifies host discovery and the allowlist. The in-thread native call was
not completed because the nested sandbox could not start in that isolated
network namespace. The standalone stdio call above separately verifies the
static tool result. No AI turn or Internet search was performed. See the
[Codex MCP guide](https://developers.openai.com/codex/mcp) and
[configuration reference](https://developers.openai.com/codex/config-reference).

**OpenCode v2 — review the server before enabling it.** The current
[OpenCode MCP configuration](https://opencode.ai/docs/mcp-servers) uses
`mcp.servers`, not a top-level host-agnostic `mcpServers` map. Its v2 local
connection has an array command and inherits the host environment. In a
separate test project, merge this new entry into `opencode.json(c)`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "ai-core": {
        "type": "local",
        "command": ["/absolute/path/to/venv/bin/python", "-B", "-m", "aicore.mcp"],
        "environment": {"AI_CORE_STATE_DB": ":memory:"},
        "disabled": true,
        "protocol": "legacy"
      }
    }
  }
}
```

The example is intentionally disabled: OpenCode normally connects
automatically and inherits the surrounding environment. Use a clean profile
without vendor keys, review the available tools and permissions, and run the
standalone smoke check before setting `disabled` to `false`. Then inspect
`opencode mcp list`. The v2 JSON example was checked against the
[official configuration schema](https://opencode.ai/config.json); it has not
been loaded in an actual OpenCode process in this validation. Older OpenCode
versions use different configuration keys; check the host version.

中文提示：Codex 示例只暴露离线的 `list_providers`，OpenCode v2 示例默认
禁用；均需先安装并验证本地 wheel、核对绝对路径、准备不含供应商密钥的隔离环境，
再由使用者明确接入。不改变真实计费数据库，不自动执行搜索、模型调用或付费操作。

The [official signed identity directory](../catalog/README.md) is a separate,
explicitly opted-in advisory feed. It does not grant provider access or change
routing/billing. This is a local MCP setup, not a public endpoint or automatic
installation from an external MCP registry.


### Embed the Python runtime (no HTTP server)

Use `from aicore import Core, Settings, new_session_id`. Reuse one `Core` per
trusted Python application and its durable SQLite state to share attempt limits.
`core.chat(request)`, `core.stream(request)`, and `core.models(provider)` use
the same gateway and catalog logic as the service. With `Core()`, paid chat is
off. Use `Core(Settings.from_env())` only when your host deliberately supplies
its runtime configuration. A context manager closes the runtime-owned database;
a caller-supplied store stays caller-owned. Close interrupted streams before
closing the runtime. Returned tools are data, not actions.

Run the offline Observatory-style reference from the repo root:
`python -m examples.embedded_observatory`. It uses a synthetic fixture, no real
key, and no network. Keep the existing HTTP boundary for existing deployments
that cannot run Python 3.11+ or need caller authentication.

### Command Code Provider API

Opt in with `AI_CORE_ENABLE_COMMAND_CODE=1`, `CMD_API_KEY` and a positive
`AI_CORE_LLM_DAILY_LIMIT`; send `provider: "command-code"` and an exact
Chat Completions model. The limit counts attempts per state database, not
dollars, vendor plan credits, or per-app quotas. The route is never selected
automatically, even for models described as free by the vendor.

Command Code's current [Provider API session contract](https://commandcode.ai/docs/provider#session-id)
takes effect December 23, 2026 at 23:59 UTC (December 24 at 07:59 Beijing time);
GOAT/Pro/Max requests missing a valid ID receive an uncharged HTTP 400.
AI Core's adapter addresses Chat Completions only. Call `new_session_id()` once
**per conversation**, and reuse it for turns, streaming and caller-initiated
retries. Omitting `session_id` generates a new one-shot UUID for each call.
The explicit ID must be printable ASCII, 1–256 characters, without leading or
trailing whitespace or placeholder literals such as null/undefined. Other
providers retain their narrower existing validation. On the authenticated HTTP
gateway, an explicit JSON `session_id` takes precedence; otherwise the canonical
`CommandCode-Session-Id` and documented agent aliases are accepted in vendor
priority order, including `x-session-id`. They are never forwarded to unrelated
providers. Duplicate values of the selected header are rejected.
The CLI accepts `--session-id`. Generated examples require
`COMMAND_CODE_SESSION_ID` from the caller's environment; set a new value for
each independent conversation. Docker Compose passes the opt-in and credential
settings explicitly (both remain off/empty by default). It is not an idempotency key; do not automatically
replay partial streams. The header goes only to the [official Provider API](https://commandcode.ai/docs/provider#session-id);
model discovery sends no session header. Responses, Messages, image generation
and System One are outside this adapter. Upstream failures retain the gateway's
sanitized error format. Native Hermes v1.0.8+ supports the direct official host;
older or relayed clients must independently verify session continuity through
their gateway. AI Core does not change their configuration or infer upstream
compatibility from a model name.

### Optional online model metadata (separate from routing)

[Rehearse offline with a disposable test key](CATALOG-REHEARSAL.md).

Use the [signed catalog extra with a verified local wheel](DISTRIBUTIONS.md#signed-catalog-extra).
Keep the optional verifier separate from the default offline install.
A trusted host can create `aicore.catalog_snapshot.SignedCatalog(store,
url=..., public_key=...)` using its own fixed HTTPS JSON URL and pinned raw
32-byte Ed25519 public key. Use a persistent `Store`. Call `read()` for
offline startup and `refresh()` when your host explicitly requests a refresh.
This never runs automatically, uses no model credentials, and does not replace
`Core.models()` or provider discovery. The result is display metadata only
(model identity and a short feature allowlist); it grants no account access.

The following Python example uses a private durable database, an operator-owned
URL and the raw key from the host release. Keep all three outside app requests.
There is no remote catalog CLI or automatic background refresh.

```python
from contextlib import closing
from aicore.catalog_snapshot import SignedCatalog
from aicore.store import Store

def display_catalog(db_path, trusted_url, pinned_key, *, check=False):
    with closing(Store(db_path)) as store:
        catalog = SignedCatalog(store, url=trusted_url, public_key=pinned_key,
                                channel="stable", ttl_seconds=3600)
        return catalog.refresh() if check else catalog.read()
```

Since 1.18, refresh spends a shared slot before I/O. The scope includes the
exact URL, channel and public key. All processes must share the SQLite file,
synchronized wall time and a consistent TTL (integer 60–86400 seconds, default
3600). A slot expires at the start time rounded up to a second plus TTL.
One GET is admitted per slot including conditional requests. Other calls get
status deferred, requests 0 and the current verified or bundled data. They do
not wait for the network. Read again to see a completed update. A crash leaves
last_refresh pending until a new claim. A very slow response can overlap the
next slot but cannot overwrite its winner. No retry is scheduled by Core.
Separate DBs, different scope keys and older clients are independent.
A v1 signature authenticates the channel and payload, not the URL. Pin
distinct keys or channels for independent publishers. A mirror serving the
same key and channel could replay the same payload.

The built-in transport reuses bounded ETag and Last-Modified validators only
for the verified digest. Legacy injected transports can still return JSON
without HTTP validators. A 304 requires a conditional request and a still
verified matching cache. Successful checks update checked_at. The first
failure delays the next explicit attempt by one TTL from failure. Consecutive
failures double that interval up to a day. A longer upstream Retry-After wins.
Use next_refresh_at and last_refresh for diagnostics. Times are Unix seconds.

Local observation of a new revision starts first_seen_at. local_age changes
from recent to stale after 24 hours even on repeated 304 or identical
responses. Bundled data, legacy rows with no observation time and clock
rollback before the last check report unknown. Signature expiry remains
unknown (signature_expires_at is null). Neither age nor a valid signature
proves recency at the publisher, account eligibility, price or free access.
The additive scheduling table can remain during rollback.

The publisher constructs a catalog with keys `schema_version` (1),
`channel` (e.g. `stable`), increasing integer `revision`, and `models`
(each row has only `provider`, `id`, and `features`). Call
`sign_snapshot(snapshot, ed25519_private_key)` in a trusted release job and
publish the returned JSON atomically. Keep the private key out of Git and
consumer installations. Configure the URL and public key through the host
release, not through the online document. No production key or URL is bundled.
See the [opt-in stable feed](../catalog/README.md) for explicit host configuration.

If networking, signature checks, schema checks, or revision checks fail,
consumers retain the last verified snapshot or fall back to the bundled
revision zero. Same-revision conflicting content is rejected. To roll back
content, re-sign the earlier list with a **higher** revision; never delete the
state database to downgrade. Key rotation requires updating the pinned host
configuration; its new trust scope starts from the bundled data. This is not
a freshness or availability guarantee: a hostile mirror can withhold updates.
The snapshot cannot write endpoints, keys, budgets, executable code or paid
route switches.

## Gemini response evidence

Since 1.19.0, native Gemini GenerateContent responses may include a top-level
`gemini_metadata` object on chat results and SSE chunks. Its optional fields
follow [Google's response reference](https://aistudio.google.com/api-reference/generate-content#Resource:GenerateContentResponse).
Read `modelVersion` for the reported model. The existing `model` remains the
requested route. Never substitute it for a missing reported version.

For example, a synthetic result with `promptTokenCount=10000`,
`candidatesTokenCount=1000`, `thoughtsTokenCount=1000` and
`toolUsePromptTokenCount=0` can report `totalTokenCount=12000`. Use this
reported total when available. The legacy nonstream `usage.total_tokens`
remains 11000 and `known` only covers prompt and candidate counts.
`cachedContentTokenCount` is already included in the prompt. Do not add
thoughts or tool prompts again to the reported total.

Absent or invalid fields are unknown. Explicit zero is retained. Stream
metadata may arrive separately with empty choices. Track model changes and
treat usage as per-frame snapshots, never additive deltas. A repeated,
partial or interrupted stream does not prove complete usage. No raw thoughts
are added to metadata. The local usage ledger keeps its existing route,
prompt and candidate columns. This evidence does not activate a shadow
charge, change a receipt or establish a price or account entitlement.
