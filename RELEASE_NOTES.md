# AI Core v1.2.0 — Embedded search harness and provider updates

This minor release collects the changes since v1.1.0 and adds an optional embeddable Swift search-contract module without changing existing provider, quota or HTTP/MCP API defaults.

## Included

- Existing post-v1.1.0 changes in **d15a759**: provider routing and hardening updates (24 model-provider profiles before the follow-up release commit, on-demand official model discovery and free-model discovery, reasoning-effort controls, GitHub Copilot CLI support, search cache/coalescing/concurrency/cooldown fixes, store path/cache fixes and MCP schema/dispatch alignment).
- Existing post-v1.1.0 change in **26c4c5c**: 25 registry model-provider profiles and Gemini model support through the official isolated Antigravity CLI provider `agy`; it is text-only, non-streaming and separate from `GEMINI_API_KEY`, never selected by the free/default route, and subject to account/CLI limits.
- Optional embeddable **AICoreSearch** SwiftPM library (`Package.swift`, module `AICoreSearch`, sources under `clients/swift/SearchHarness`, tests under `clients/swift/SearchHarnessTests`). It is a host-integrated library module with no standalone HTTP API or service: retrieval, model credentials/transport, policy and final verification remain host-injected ports. It requires no Python service, AppKit or third-party packages; the legacy `clients/swift/AICoreClient.swift` client remains separate and independently typecheckable.
- Versioned C0 search-harness contracts for H1 (`v1`) and H2 (`v2`) with deterministic offline fixtures pinned by SHA-256 in `contracts/search/` and synchronized test copies; coverage includes H1 final-answer bridging, H2 freeze/revision/prefix/publication rejection, capabilities, budgets and replay behavior.
- Swift CI keeps `swiftc -typecheck clients/swift/AICoreClient.swift` and adds `swift test -j 2 --no-parallel` plus `swift build -c release -j 2`. Existing provider/quota defaults and automatic release workflow triggers are unchanged.

## Verification and boundaries

Release verification uses Python 3.12 release-contract tests and required parsing/text checks locally; the unchanged Swift harness sources are handed to the repository CI for offline Swift tests and release build. CI covers offline provider, security, budget and contract tests on Python 3.11–3.13, TypeScript/Swift/Kotlin checks, and Docker/Compose smoke checks. Tests use fictional fixtures and mock ports only: they do not use paid vendor API credentials, make live provider/model/search calls, or establish real provider account entitlement, quotas, uptime, production-grade free tiers, or real model quality. Local LLM use still requires installed model weights and resources; `agy` and Copilot CLI routes depend on the installed official CLI, account keyring/sign-in and vendor limits. Live checks require operator credentials and consent. No downstream application repository is modified by this release; `AICoreSearch` has no separate production service or HTTP API of its own.

MIT licensed. See the repository's documentation for deployment and operation.
