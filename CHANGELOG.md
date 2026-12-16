# Changelog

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
