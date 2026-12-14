# Compatibility and provider capability policy

## Protocol boundaries

- `openai` — Chat Completions compatibility only. Parameters, reasoning, tool calls and SSE vary by model/provider. Do not assume full OpenAI Responses API compatibility.
- `anthropic` — native Messages mapping; text and tool calls, not full multimodal parity.
- `gemini` — native generateContent mapping; text and tool calls, not full multimodal parity.
- `ollama` — native local or cloud chat, with NDJSON streaming; local cloud-proxied IDs may cost money.
- `copilot-cli` — isolated official GitHub Copilot CLI in text-only, non-streaming mode. The exact model ID is entered manually; the selected model controls which CLI effort levels are accepted.
- `agy` — official Google Antigravity CLI in isolated headless mode, Gemini slugs only; text-only and non-streaming, with file/command/URL/MCP tools denied. Gemini API keys are not forwarded.
- `catalog-only` — listing/metadata only; invocation is not supported until a native adapter is implemented.

## Reasoning effort

The v1 `reasoning_effort` request field is optional and defaults to `auto`, which sends no effort override. Explicit levels require verified per-model metadata or a documented provider/model mapping. DeepSeek uses the official OpenAI-compatible field and `thinking` toggle; Ollama's native adapter uses the selected model's exact `/api/show` `thinking.values` via `think`. A model with no published support rejects an explicit override. OpenCode Go additionally requires a stable caller-provided `session_id`, forwarded as `x-opencode-session`.

A registered provider does **not** prove a valid account, model permission, enabled tools or live compatibility. Live connection tests require operator credentials and explicit consent.
The `agy` provider uses account-visible CLI model choices and quota; it does not imply a free tier.

## Search capabilities

| Source | Category | No API key | Recency |
|---|---|---:|---|
| You.com free MCP | live general web/news | Yes (free eval) | Day/week/month/year; not exact 90d |
| Wikipedia | general reference | Yes | No (page revision is not publication date) |
| HN Algolia | technology news | Yes | Yes |
| OpenAlex | academic | Yes (limited) | Yes |
| Crossref | DOI metadata | Yes | Yes |
| Europe PMC | biomedical | Yes | Yes |
| Stack Overflow | developer Q&A | Yes | Yes |
| Open Library | book catalog | Yes | No |
| SearXNG | self-hosted | Yes if deployed | Instance-dependent |
| Tavily, Firecrawl, TinyFish, Parallel, Exa, Brave | vendor APIs | Key/terms dependent | Provider-dependent |
| Perplexity, You.com, Jina, NewsAPI | vendor APIs | Key required for REST | Provider-dependent |

The 19 registered entries include keyless general-web search and specialist corpora. The hosted MCP free tier is evaluation-only and does not guarantee availability. NewsAPI's free developer tier may **not** be used in production. You.com's separate free MCP profile is not equivalent to its keyed REST API.

## Cross-platform clients

| Client | Transport | Streaming | Notes |
|---|---|---|---|
| Python | stdlib HTTP | Gateway response only | No external runtime dependency |
| TypeScript | fetch | SSE | Node.js 18+ or modern browser |
| Swift | URLSession | SSE via async bytes | macOS/iOS runtime constraints |
| Kotlin | HttpURLConnection | Callback SSE | Call on background thread |

Android `127.0.0.1` means the *device*, not a host computer. Docker `127.0.0.1` means the container, not the host. Use a trusted reachable gateway with TLS, credential storage and network policy. Do not embed provider secrets in distributed clients.

## Stability gates

- Wire compatibility: JSON schema, documented status codes and streaming event order.
- Budget safety: shared paid quota for streaming and non-streaming, separate hard limits for explicit free hosted routes.
- Security: no arbitrary external provider URLs from untrusted requests; public fetch uses pinned DNS and TLS.
- Traceability: search hits retain URL, source name, rank, publication timestamp when known, and caveats about unknown recency.
