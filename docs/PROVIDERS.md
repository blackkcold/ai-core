# Provider and Search API Catalog

This lists registered adapters, not guaranteed live access, account entitlement or billing. Verify each official endpoint, price and access policy before using it in production. The authoritative registration files are aicore/providers.json, aicore/search.py, aicore/search_free.py and aicore/search_extra.py.

## Model providers (26 registry profiles)

| Group | Provider IDs | Adapter | Notes |
|---|---|---|---|
| Major native | openai, anthropic, gemini | OpenAI Chat / native Messages / native generateContent | Capabilities vary by model |
| Aggregators and CLI | openrouter, opencode-go, opencode-zen, command-code, github-copilot-cli, agy | OpenAI Chat / official CLIs | Zen uses its official OpenAI-compatible inference route; Go needs a stable session ID; Copilot and `agy` use their official CLIs |
| China / Asia | deepseek, kimi, glm, minimax, volcengine-ark, tencent-tokenhub, alibaba, siliconflow | OpenAI Chat | Regional endpoints and manual model IDs may be required |
| Other hosted | xai, mistral, groq, together, fireworks, cerebras | OpenAI Chat | OpenAI-compatible does not promise Responses API parity |
| Local / cloud Ollama | ollama-local, ollama-cloud | Native Ollama | Local no-key; cloud needs key and can cost money |
| Local OpenAI API | lm-studio-local | OpenAI Chat | Only works after a local engine is started and model loaded |

Provider-specific endpoint and authentication details live in `aicore/providers.json`. OpenCode Zen lists models from `https://opencode.ai/inference/v1/models` and chats at `https://opencode.ai/inference/openai/v1/chat/completions`; Go uses the `/inference/go/v1/models` catalog, `/inference/go/openai/v1` chat base and `x-opencode-session`. Ollama Cloud uses the authenticated native `https://ollama.com/api/tags` and `/api/chat` routes. Ark uses `GET /api/v3/models`. Tencent Hunyuan and partner models use TokenHub (`https://tokenhub.tencentmaas.com/v1`; international accounts use `https://tokenhub-intl.tencentmaas.com/v1`) and `TENCENT_TOKENHUB_API_KEY`.

Command Code is an opt-in Chat Completions route; see [integration settings](INTEGRATION.md#command-code-provider-api).

GitHub Copilot is a separate `github-copilot-cli` provider. It does not call the retired GitHub Models service and does not impersonate an undocumented Copilot HTTP API. Install/sign in with the official `copilot` CLI, or explicitly set `COPILOT_GITHUB_TOKEN`; AI Core forwards only that dedicated token and never forwards `GH_TOKEN`, `GITHUB_TOKEN` or other provider keys. Select the exact model manually from the CLI's official model picker. The isolated invocation pipes prompt text through stdin, restricts available tools to `ask_user` while also disabling it, denies read/write/shell/URL/memory tools, disables built-in MCPs, custom instructions and client telemetry, and does not claim streaming support.

`agy` is a separate Google Antigravity CLI provider for Gemini model slugs only. It uses the official CLI's native OS keyring sign-in in an isolated temporary home and working directory; AI Core does not read or forward `GEMINI_API_KEY`, other API keys, or home-directory credential/config files. It is not the Gemini API provider and is never selected by the free/default route. Discover account-visible Gemini slugs explicitly with `ai-core models --provider agy`; the documented text output is parsed conservatively, cached, and falls back to manual entry if unavailable or unrecognized. Model effort levels are exposed only when the exact catalog entry or official model docs establish them. Chat is text-only and non-streaming, and the CLI is run with file, command, URL and MCP tools denied. Orchestrator and third-party model entries are excluded. See [Antigravity Gemini setup](AGY_GEMINI.md).

Registered does not imply successful live vendor authentication. External API probes require account credentials and operator consent. Official provider model-list endpoints are preferred; Models.dev is an unverified optional community reference.

### Model discovery and reasoning

`GET /v1/models?provider=...` fetches only that provider's model catalog. Results are cached per provider, region, tenant and credential fingerprint; `agy` runs its official CLI only for an explicit catalog request and caches account-visible Gemini slugs; concurrent refreshes coalesce, failures use a short retry pause and the last remote catalog remains available as a stale fallback. Local empty catalogs are retried quickly and are not retained as stale data. `refresh=1` forces a single refresh. Model selection does not imply entitlement or a free tier.

`GET /v1/providers/{id}/capabilities?model=...` returns cached model capabilities. For a selected Ollama Local model, this call may make one on-demand `/api/show` request to learn the exact native `think` values; ordinary `auto` chats do not fetch it repeatedly. `reasoning_effort=auto` leaves the provider default unchanged. Explicit values are sent only when the model catalog or a documented provider/model family confirms support. DeepSeek maps `minimal` to `low`, `medium` and `xhigh` to `high`, and passes `max`; `none` disables thinking. Ollama sends the model's exact supported name via `think`, or `false` for `none`; unsupported values fail closed. Copilot CLI's levels are model-dependent and are labeled as such rather than advertised as per-model discovery. `agy` uses `--effort` only when the cached account catalog or official model documentation verifies levels for the selected Gemini slug; unsupported or unknown explicit levels fail before budget reservation.

Paid cloud inference remains disabled by the default daily limit (`AI_CORE_LLM_DAILY_LIMIT=0`). The opt-in hosted free model route has its own `AI_CORE_FREE_CLOUD_DAILY_LIMIT`; local inference is unmetered only when the model is not an Ollama cloud proxy. These dispatch counters are not vendor invoices.

### Free model selection

1. Discover local Ollama models from its native model list. Exclude cloud-proxied model IDs from free selection.
2. Discover local LM Studio models from its local OpenAI model listing.
3. If an operator already provided an OpenRouter key, allow the explicitly free **openrouter/free** route under its separate guarded quota.
4. Fail closed with an installation hint if no local model or permitted free route is ready. Never silently call paid models.

The HTTP service and default search start without a provider API key. Keyless model inference still requires an installed local engine and model. For Docker, enable the optional local-llm profile to download a small Qwen model.

## Search (19 registered adapters)

| ID | Corpus / usage | Authentication | Default |
|---|---|---|---|
| you-free-mcp | Real-time general web/news, hosted MCP | No key, vendor eval free tier (100/day advertised) | On, capped at 60/day |
| wikipedia | Encyclopedia and facts | None | On |
| hackernews | Tech news and discussions | None | On |
| openalex | Academic works metadata | Public API | On |
| crossref | DOI/publication metadata | Public API | On |
| europepmc | Biomedical publication metadata | Public API | On |
| stackoverflow | Developer Q&A | Public API | On |
| openlibrary | Book metadata | Public API | On |
| tavily | Web search | Experimental keyless or keyed | Off |
| firecrawl | Search and extraction | Key normally required | Off |
| tinyfish | Web search | Key required | Off |
| exa | Semantic search | Key required | Off |
| parallel | Web search | Key required | Off |
| brave | Independent web index | Key required | Off |
| perplexity | Web search | Key required | Off |
| you | You.com REST, distinct from keyless MCP | Key required | Off |
| jina | Search | Key required | Off |
| newsapi | News monitoring | Key; free developer account cannot be used in production | Off |
| searxng | Self-hosted metasearch | Local instance with JSON enabled | Off |

Web search supports query, limit, provider, category (general/research/news/developer/books), language, recency, mode and max_attempts. Sources do not provide identical indexes, so the router retains provenance. A missing publication date is never presented as verified recency; unsupported time windows fail explicitly.

Search mode free-first stops when a provider returns results; deep may aggregate several enabled sources within configured attempt limits. Page fetch is a separate HTTPS-only tool with public-IP/TLS protections. AI Core does not autonomously execute a returned tool call.

## Maintenance gate

1. Inspect official docs for endpoint, authentication, API version, region, model-list behavior, quotas and schema changes.
2. Add deterministic request/response/error fixtures, with SSE and tool-call cases when relevant.
3. Cover 401/402/429, 5xx, timeouts, invalid data, recency and concurrency budgets.
4. Require Python, TypeScript, Swift, Kotlin and Docker CI success before release.
5. Test actual third-party accounts only with a low-budget opt-in online check; without credentials label the adapter **offline contract only**.
6. Preserve the public v1 interface or release a documented breaking major version.

## Official reference documentation

[You.com free MCP](https://you.com/docs/agents/mcp-server) · [Ollama API](https://docs.ollama.com/api/introduction) · [LM Studio](https://lmstudio.ai/docs/developer/openai-compat) · [MediaWiki](https://www.mediawiki.org/wiki/API:Search) · [OpenAlex](https://help.openalex.org/api/) · [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) · [Europe PMC](https://europepmc.org/RestfulWebService) · [Stack Exchange](https://api.stackexchange.com/docs) · [Open Library](https://openlibrary.org/dev/docs/api/search) · [SearXNG](https://docs.searxng.org/dev/search_api.html)

See also [Chinese provider guide](PROVIDERS.zh-CN.md), [Compatibility](COMPATIBILITY.md), [Maintenance](MAINTENANCE.md) and [Security](SECURITY.md).
