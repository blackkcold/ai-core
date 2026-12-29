# AI Core

[![Version](https://img.shields.io/github/v/release/blackkcold/ai-core?label=version)](https://github.com/blackkcold/ai-core/releases/latest)
[![CI](https://github.com/blackkcold/ai-core/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/blackkcold/ai-core/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
[![MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-green)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

A lightweight, source-available AI integration core for multiple applications: an embeddable Python SDK, local MCP server, CLI and REST model gateway for chat, search and image capabilities.

## Choose your integration path

- **Build an app or agent without another service:** embed `aicore.Core` in a Python process; use the [integration guide](docs/INTEGRATION.md#embed-the-python-runtime-no-http-server).
- **Give an existing agent web search and model tools:** connect the local [MCP stdio server](docs/INTEGRATION.md#local-mcp-for-agents) ([Codex / OpenCode v2 config](docs/INTEGRATION.md#host-specific-local-mcp-configuration)), or run the CLI for a one-time task. Listing providers is offline; real web queries require network access and respect provider quotas.
- **Keep model routing private or cost-bounded:** combine a local Ollama / LM Studio model, [virtual budgets](docs/BUDGETS.md), [advisory pricing](docs/PRICING.md) and [capability recipes](docs/BUNDLES.md). A displayed model ID or free-tier label is not account entitlement or a promise of free inference.

This is a library and capability runtime, not a hosted inference service or a mandatory management UI. It does not install a model, enable paid inference or execute a model's proposed tools on your behalf.

## Features

- 26 model-provider profiles, on-demand official model discovery and free-model discovery
- Chat, tool calls, normalized streaming, model-aware reasoning controls and OpenAI/Anthropic/Gemini/Ollama adapters
- 19 search sources: credential-free public sources, opt-in keyed APIs and self-hosted search
- Authenticated REST gateway, MCP tools, safe HTTPS reader, caching and usage quotas
- Python, TypeScript, Swift and Kotlin clients; Docker or local deployment
- Local-first free inference with Ollama or LM Studio; optional keyed OpenRouter free route
- Embedded Python `Core` for chat, model discovery, search and streaming events without an HTTP server
- Opt-in Command Code Chat Completions with conversation-scoped session IDs; optional Ed25519-signed advisory model catalog refresh
- Optional `agy` route through the official Antigravity CLI for Gemini models; separate from `GEMINI_API_KEY`

## Install

For Python 3.11+, download the wheel from [blackkcold/ai-core GitHub Releases](https://github.com/blackkcold/ai-core/releases/latest) and [verify its checksum before installing](docs/DISTRIBUTIONS.md#offline-checks).

**Package identity** — distribution `blackkcold-ai-core`, Python import `aicore`, CLI `ai-core`, MCP stdio `ai-core-mcp`. This workflow does not publish to PyPI. Avoid `pip install ai-core` because the same name on PyPI belongs to another project. Use the verified local wheel even when installing the [optional signed catalog extra](docs/DISTRIBUTIONS.md#signed-catalog-extra).

For an editable source checkout, run the following commands.

```bash
git clone https://github.com/blackkcold/ai-core.git
cd ai-core
python -m pip install -e .
ai-core serve
```

Gateway: `http://127.0.0.1:8765`. No vendor API key is required to **start** the service or use default public search.

## Free AI without an API key

Install [Ollama](https://ollama.com/download) and run:

```bash
ai-core setup-free                  # pulls qwen3:0.6b (~523 MB)
ai-core chat --prompt "Hello"       # auto-selects an installed local model
ai-core free-models                 # local readiness + keyed free-tier options
```

Alternatively start LM Studio's local server with a model. No local runtime/model means **chat is not available** without a provider key. Hosted free tiers such as `openrouter/free` still require an account API key and have limits. Paid cloud inference is disabled unless explicitly budgeted.

Use `ai-core free-models --offline` for [access conditions and official sources](docs/ACCESS.md).
Run `ai-core free-models --provider openrouter --doctor` to check local credential presence
and evidence age without submitting a prompt. Neither command verifies account eligibility.

## Capability preview

[Use OpenAI Python or Ollama Python with a private chat budget](docs/PRIVATE-SDK.md) through a host-owned adapter.

[Configure chat, search and image in one file](docs/BUNDLES.md). Generate it with `ai-core capsule bundle-example --model llama3.2:latest`. Inspect it offline and keep approvals in the host.

[Run a local chat recipe](docs/CAPSULE.md) in Python or with `ai-core capsule`. Inspect the plan offline and explicitly bind a local Ollama budget before invoking.

[Search public English Wikipedia](docs/SEARCH-CAPSULE.md) without a chat model. Plan offline, explicitly authorize a public query and receive deduplicated sources with evidence IDs.

## Local project budgets

Use [virtual budgets](docs/BUDGETS.md) for a dedicated, non-streaming Ollama chat path. Run `ai-core budget --help` for local management. Existing chat commands remain independent.

## Offline pricing

Run `ai-core pricing catalog` for [selected price candidates](docs/PRICING.md#candidate-review) with sources and review dates. This offline view never selects a model.


Run `ai-core pricing list` to inspect reviewed rates. See [quotes and shadow events](docs/PRICING.md)
for exact usage units and the optional OpenRouter metadata refresh. No automatic charges or live provider calls occur during quotes.

Operators can [observe OpenRouter chat usage](docs/PRICING.md#openrouter-observation)
with `AI_CORE_CAPTURE_OPENROUTER_USAGE=1`. Off by default. Router credits and
upstream reports stay separate and never change quotas.

## Image generation

[Bridge a text model to reviewed image generation](docs/IMAGE-CAPSULE.md) with a separate request ID, count limit and receipt. Paid submission is off by default.

Run `ai-core image capabilities` offline. The [image guide](docs/IMAGES.md)
covers explicit paid approval, separate daily limits and review of inert tool
proposals. Generation is disabled by default. Only Python and the CLI can submit requests.

## Operator profiles

In a fresh directory, use `ai-core profile example > profile.json` in a UTF-8 shell.
On Windows PowerShell 5.1 use `ai-core profile example | Set-Content -Encoding utf8 profile.json`.
Then run
`ai-core profile validate profile.json`. The example starts disabled.
[Configure an exact local model, check readiness and send a single prompt](docs/PROFILES.md).

## Search

Use [Search Core](docs/SEARCH_CORE.md) through Python `Core.search`, `Core.search_events` or the HTTP clients. Run `python -m examples.embedded_search` for an offline example.

```bash
ai-core search "Python"
ai-core search "research papers" --provider openalex
ai-core search "startup news" --provider hackernews
```

Default web search uses the official keyless You.com MCP evaluation profile (up to 100 provider queries/day); specialist public indexes cover research/reference. Free quotas and uptime are vendor-controlled. Select `category=research|news|developer|books` in the HTTP/MCP request to route by corpus.

## Docker

```bash
cp .env.example .env
export AI_CORE_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
docker compose up -d --build
# Optional local inference; pulls ~523 MB model:
docker compose --profile local-llm up -d --build
```

Configure search keys and paid budgets explicitly in the environment. Docker does not automatically inherit a host-only local LLM server.

## Documentation

[Providers](docs/PROVIDERS.md) · [Antigravity Gemini](docs/AGY_GEMINI.md) · [Integration](docs/INTEGRATION.md) · [Compatibility](docs/COMPATIBILITY.md) · [Maintenance](docs/MAINTENANCE.md) · [Security](docs/SECURITY.md)

## License

The repository's original project material is available under [MITNC-1.0](LICENSE) (`LicenseRef-MITNC-1.0`), a source-available license, not OSI-approved open source. Earlier releases retain their original licenses; third-party components and independently licensed material retain their own terms.
