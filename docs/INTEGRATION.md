# Integration and deployment guide

## Local development

Install Python 3.11+, then:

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

Call `new_session_id()` once **per conversation**, and reuse it for turns,
streaming and caller-initiated retries. Omitting `session_id` generates a new
one-shot UUID for each call. It is not an idempotency key; do not automatically
replay partial streams. The header goes only to the [official Provider API](https://commandcode.ai/docs/provider#session-id);
model discovery sends no session header. Responses, Messages, image generation
and System One are outside this adapter. Upstream failures retain the gateway's
sanitized error format.
