# Changelog

## 1.19.1 — 2027-01-01

- Include required cache hints on MCP 2026-07-28 `tools/list` responses. Legacy inventory and tool order are unchanged.

## 1.19.0 — 2026-12-30

- Expose optional Gemini provider model version and native token counts in chat and SSE alongside legacy counters. No change to rates, dispatch or billing.

## 1.18.0 — 2026-12-28

- Share explicit signed catalog refreshes across SQLite users. Add bounded scheduling, conditional GET, retry backoff and local age evidence. Preserve the advisory-only v1 schema and offline reads.

## 1.17.0 — 2026-12-27

- Group local chat, public search and reviewed image recipes in one optional file. Inspect all capabilities offline and retain independent execution and consent.

## 1.16.1 — 2026-12-27

- Respect dated and long Retry-After values across search projects sharing SQLite. Recheck before quota reservation and keep the longest provider cooldown.

## 1.16.0 — 2026-12-27

- Add a trusted image capsule with inert chat proposals, explicit paid review, durable dispatch IDs and separate image receipts. Reuse the existing metered route and daily image counter.

## 1.15.0 — 2026-12-27

- Add an opt-in English Wikipedia recipe for trusted Python and CLI hosts with a Node example. Reuse Search Core events, quotas and evidence without loading a chat model. Guard duplicate dispatches in the existing SQLite transaction.

## 1.14.1 — 2026-12-27

- Include the required completion discriminator and server metadata on recoverable MCP 2026-07-28 tool errors. Preserve legacy results and JSON-RPC errors. Add installed stdio checks and isolated SDK examples.

## 1.14.0 — 2026-12-27

- Preview chat.private recipes with zero-network planning, one guarded Ollama invocation and a separate receipt in Python and the CLI. Keep existing profile and network entry points independent.

## 1.13.0 — 2026-12-27

- Maintain project totals and open holds transactionally for virtual budgets. Add offline audit and explicitly confirmed rebuild from the immutable journal. Keep v1.12 writers compatible.

## 1.12.0 — 2026-12-27

- Add opt-in virtual project budgets for exact local Ollama chat through the budget CLI and Python ProjectBudget. Persist holds, settlement, releases and corrections. Keep ordinary entry points unchanged.

## 1.11.0 — 2026-12-27

- Add an offline candidate catalog and read-only daily price review. Track direct documentation and OpenRouter separately. Keep reviewed rates and shadow usage unchanged.

## 1.10.0 — 2026-12-27

- Add opt-in OpenRouter Chat Completions shadow observation, including verified final stream usage. Keep router credits and upstream cost reports separate. No extra requests or dispatch budget changes.
- Preserve the existing CLI, HTTP/MCP and SDK chat shapes. Extend local shadow outcomes with an optional versioned observation.

## 1.9.0 — 2026-12-27

- Add offline decimal quotes for reviewed OpenAI and DeepSeek text rates, with explicit windows and unknown outcomes.
- Add opt-in project shadow events with frozen price rows and separate provider reports. Keep dispatch and quotas unchanged.
- Add an explicit, bounded OpenRouter text metadata refresh for local review. Candidate rates never enter quotes automatically.

## 1.8.0 — 2026-12-27

- Add offline access evidence and credential diagnostics to free-models and Python. Document onboarding cases and evidence expiry. Retire the deprecated Gemini 2.5 Flash suggestion.
- Restrict OpenRouter tools to client function proposals. Provider-operated tools may execute remotely and incur independent charges.
- Verify installed offline diagnostics and repeated image quota denial on Linux and Windows.

## 1.7.0 — 2026-12-27

- Add offline image capability discovery and explicit single PNG generation for Python and the CLI. Require a separate daily attempt limit and paid approval.
- Parse a single image function proposal for host review. Chat never dispatches tools automatically. Keep HTTP, MCP and chat profiles unchanged.
- Exercise the installed CLI on Linux and Windows with disabled gates and synthetic PNG responses.

## 1.6.0 — 2026-12-27

- Add opt-in operator chat profiles, an offline validator and doctor, and one-shot CLI and Python dispatch. Reuse the reviewed registry, model checks and shared billing limits. No HTTP or MCP routing changes.
- Add installed CLI loopback and quota checks for Linux and Windows. Local profiles refresh the model list and reject known cloud proxies. Credentials, endpoints and protocol selection remain registry-controlled.

## 1.5.1 — 2026-12-27

- Publish a universal Python wheel, source distribution, SHA-256 checksums and a build record from the tested commit. Verify installed CLI, stdio MCP and embedded search on Linux and Windows, then download and compare published assets.
- Preserve explicit SQLite `:memory:` in HTTP and MCP services, fixing Windows startup and unintended file creation. Use a durable path for persistent quotas.
- Adopt PEP 639 license metadata without changing MITNC-1.0 terms. Pin Node 24 compatible workflow actions. Preserve all platform and release gates.

## 1.5.0 — 2026-12-27

- Add embedded Python search and incremental retrieval events across the authenticated gateway and four clients. Existing JSON search, MCP, CLI and SwiftPM entry points remain available.
- Preserve source rank and provenance across URL deduplication. Add record fingerprints, cooperative stream cancellation and a shared stream deadline. The versioned cache key causes an initial cold lookup.
- Select SDK and container checks by dependency while retaining full manual, scheduled and release matrices.
- Apply MITNC-1.0 to original project material under the license change in #7. Prior releases and independently licensed components retain their original terms.

## 1.4.0 — 2026-12-24

- Add opt-in Command Code Chat Completions with stable session IDs, official HTTP agent-header aliases, validated IDs, independent conversation isolation, CLI and generated examples. Match the December 23 23:59 UTC enforcement contract; no automatic paid routing or silent retry.
- Add an in-process Python Core for chat, streaming and model discovery, sharing gateway budgets and transport.
- Add optional Ed25519-signed advisory catalog snapshots, persistent anti-rollback/equivocation safeguards and offline fallback. No default production endpoint/key or executable updates.
- Wire explicit Command Code settings through Docker Compose; retain all existing defaults and downstream integrations.

## 1.3.0 — 2026-12-16

- **SearchHarness follow-up budget**: raised the `maxSuccessfulPages` ceiling from 3 to 4 in `SearchBudgets` and the v1/v2 request schemas, so a host that already used three initial pages can offer one bounded follow-up `read`/`search` tool without discarding the initial evidence budget. Contract fixture hashes are synchronized across both consumer repositories.
- **SearchHarness failed-tool continuation**: in `jsonBatch` mode a failed tool call or a tool result that reveals no new visible spans now continues to the existing second answer turn with the tool results and the base evidence, instead of terminating the whole run as `noNewEvidence`. Timeouts, protocol violations, native continuation validation and single-permit runs keep their strict terminal behavior.
- Verified offline with 55 Swift `AICoreSearchTests` and the Python search/release contract tests; no provider or model network calls were made.

## 1.2.0 — 2026-12-16

- Includes existing changes after v1.1.0: d15a759 (24-provider routing, on-demand model discovery, reasoning-effort controls, GitHub Copilot CLI support, and search/MCP/store hardening) and 26c4c5c (25 registry profiles and Gemini support through the official isolated Antigravity CLI `agy`, separate from `GEMINI_API_KEY`).
- Added an optional embeddable `AICoreSearch` SwiftPM library (module `AICoreSearch`, sources under `clients/swift/SearchHarness`, tests under `clients/swift/SearchHarnessTests`) with host-injected retrieval, model, policy and verification ports; it has no standalone HTTP API or service and requires no Python service, AppKit or third-party packages. The legacy `clients/swift/AICoreClient.swift` remains independently typecheckable.
- Added versioned C0 search-harness event fixtures for H1 (`contracts/search/v1`) and H2 (`contracts/search/v2`), pinned by SHA-256 and covered by offline Swift/Python contract tests. Fixture replay verifies deterministic contracts and rejection behavior only, not live provider/model quality or UI integration.
- Swift CI keeps the native client typecheck and adds `swift test -j 2 --no-parallel` plus `swift build -c release -j 2`; existing provider/quota defaults and automatic release workflow triggers are unchanged.

## 1.1.0 — 2026-11-12

- Extended LLM Provider registry to 22 and search sources to 19, including official keyless You.com hosted MCP and public specialist data sources.
- Added no-key local-model auto-discovery/selection, explicit guarded OpenRouter free model fallback and optional Docker Ollama bootstrap.
- Fixed shared streaming/nonstreaming LLM paid quota; expanded protocol and provider fixtures.
- Added MCP 2026-07-28 discovery with legacy compatibility, SDK parity and Kotlin compilation CI.
- Added concise English/Chinese READMEs, deployment, compatibility and maintenance instructions, version-aware release pipeline.


## 1.0.0 — 2026-11-12

- Optional, clearly labeled Models.dev community pricing/capability reference catalog.
- Versioned 13-provider catalog, vendor-native model discovery and manual-listing boundaries.
- OpenAI-compatible, Anthropic, Gemini and Ollama text/tool-call adapter paths with normalized streaming.
- Tavily, Firecrawl, TinyFish, Exa, Parallel and Brave search contracts with keyless-first protection.
- SQLite pre-dispatch quotas, persistent cooldowns, cache and token usage accounting.
- Safe pinned-IP HTTPS page reader, HTTP and MCP gateways, per-project bearer tokens.
- Python, TypeScript, Swift and Kotlin client sources; CLI and code generator.
- Offline Python matrix tests, release gating and deployment documentation.
