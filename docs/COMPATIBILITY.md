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
| Swift | URLSession | SSE via async bytes | Legacy single-file client; optional embeddable SwiftPM `AICoreSearch` (module `AICoreSearch`, shipped as source in v1.2.0) integrates by local package path and has no standalone HTTP API |
| Kotlin | HttpURLConnection | Callback SSE | Call on background thread |

Android `127.0.0.1` means the *device*, not a host computer. Docker `127.0.0.1` means the container, not the host. Use a trusted reachable gateway with TLS, credential storage and network policy. Do not embed provider secrets in distributed clients.

## Stability gates

- Wire compatibility: JSON schema, documented status codes and streaming event order.
- Budget safety: shared paid quota for streaming and non-streaming, separate hard limits for explicit free hosted routes.
- Security: no arbitrary external provider URLs from untrusted requests; public fetch uses pinned DNS and TLS.
- Traceability: search hits retain URL, source name, rank, publication timestamp when known, and caveats about unknown recency.

## Search harness event contracts (C0 offline fixtures)

The C0 fixture contracts live in `contracts/search/v1` (H1, old final-answer bridge) and `contracts/search/v2` (H2, incremental publication). Each directory contains `request.schema.json`, `event.schema.json` and `cases.jsonl`. These deterministic offline fixtures accompany the optional, embeddable `AICoreSearch` SwiftPM module shipped as source in this v1.2.0 repository: root `Package.swift` exposes library/target `AICoreSearch` at `clients/swift/SearchHarness` with tests at `clients/swift/SearchHarnessTests`. Hosts integrate it by local package path; it requires no Python service, AppKit or third-party packages, and keeps the legacy `clients/swift/AICoreClient.swift` separate. `AICoreSearch` is an embeddable library module with no standalone HTTP API or service: hosts inject retrieval, model credentials/transport, policy and final verification through ports. These fixtures are not evidence of live provider support, real model quality or UI integration. Unknown capabilities fail closed, H1 remains final-answer only, and H2 exposes verified units only when explicitly enabled for an exact route.

- **Envelope:** every event requires exactly `version` (integer major), `runID` (opaque string), `seq` (integer starting at 1, contiguous per run), `revision` (integer 0/1/2), `kind` and `payload`. `kind` and `payload` are paired one-to-one. Unknown major versions, unknown control `kind`s and malformed payloads fail closed.
- **H1 (`v1`):** old bridge publishes only a final whole answer (`complete`) after one adopted evidence snapshot (`revision` 1); it has no `evidenceFrozen` or `verifiedUnit` events. `allowsOnlineTools` and `canSealUnits` are pinned off. Legacy `points`/`conflicts` payloads travel only inside `complete.answer`.
- **H2 (`v2`):** `stage`, `candidatePatch`, `evidenceReplaced`, `evidenceFrozen`, `verifiedUnit`, `complete`, `ended`. Evidence replaces V1 with V2 only before freeze; existing sentence refs and sources are append-only and immutable; publication requires the single final frozen view and preserves any verified prefix; `ended` is emitted once. The checked-in seven-frame trajectory is the reference normal case.
- **Switches and budgets:** capabilities follow the Swift `ModelCapabilities` switch names independently (`listOnly`, `answerOnly`, `jsonBatch`, `nativeBatch`, `canStreamText`, `canResumeTools`, `canStreamToolArgs`, `canSealUnits`); H1 additionally fixes `allowsOnlineTools=false` and `canSealUnits=false`. Request budget names and hard ceilings follow `SearchBudgets`; hosts may narrow but not enlarge them. Ended `usage` counters are checked against those budgets.
- **Pinned fixtures:** both repositories pin the same SHA-256 values and read only their own copy; neither test nor CI discovers another working tree. No replay fixture is a substitute for real model/search integration.

| File | SHA-256 |
|---|---|
| `contracts/search/v1/request.schema.json` | `8cb43bb18e2fda208a51ce38936d05e20406da1c0b5c51cadcbda517faa68637` |
| `contracts/search/v1/event.schema.json` | `439ccc54be3dcb775b5c34193aa8bf26a769f21ee86213a77e8c84ce89bf289f` |
| `contracts/search/v1/cases.jsonl` | `d081739d284ab8596b55349298325bb4bec905b6284f05fc7182a3ec57ad08f1` |
| `contracts/search/v2/request.schema.json` | `060cfeadf8f2475de60c75c176395f282f63a0b38d9d38be7eb2f142a5e92e0a` |
| `contracts/search/v2/event.schema.json` | `080dc6afe5a8faaf16f7ce4b3d31beee07343916156ae5bbd893657f53db269d` |
| `contracts/search/v2/cases.jsonl` | `717bfc715c32ecaead620b01cbd06e3610e0534077fa84acd0fce7f1e32b7817` |
