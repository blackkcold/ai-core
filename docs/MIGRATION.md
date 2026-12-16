# Incremental integration plan (no downstream repositories altered by this release)

Existing applications remain independently deployable. Integrate behind a feature flag, compare outputs and latency, and provide an immediate rollback to their previous transport.

| Application | Existing code to evaluate | Adopt from AI Core | Keep locally |
|---|---|---|---|
| news-bar | Sources/NewsBar/Services/Search/*, Services/AI/* | shared search policy and Swift SDK after contract parity | macOS secure key store, UI, evidence ranking, research pipeline |
| weibo-rd-observatory | src/ai_providers.py, src/intel/research/provider_catalog.py, search_client.py | Provider Registry, model discovery, search routing | research, analysis, fact verification and database |
| brand-dashboard | apps/api/app/ai/providers.py, connectors/live_search.py | Provider selection, common search, chat | entity/evidence storage, verification policy |
| alpha-loop | src/alpha_loop/agents/factor_planner.py and llm_ledger.py | LLM transport and model endpoints | immutable scientific admission, research ledger, trade authorization |
| family-ledger | src/core/ai/adapter.ts and dialect.ts | shared endpoint metadata and TS client if policy permits | privacy-first BYOK browser direct mode, financial data governance |
| sidexplorer | src/providers/registry.ts | common model metadata and transport config | browser UI and local OpenCode integration |
| open-mem | plugin/src/review/provider.ts and config.ts | Provider Registry / model discovery | memory pipeline and review restrictions |
| trendnews | trendradar/ai/client.py | shared Registry and search tools | LiteLLM orchestration and app-specific summarization |
| openchamber | OpenCode SDK integration | optional external MCP server only | original provider/runtime SDKs |

## Migration gates

1. Pin the old application's baseline commit and create deterministic old/new request and response fixtures.
2. Use a thin adapter to map app types to AI Core v1. Test auth, cancellation, retries, 402/429, streams, tool calls, data provenance and cost behavior.
3. Shadow test with no paid API calls. Compare evidence identity, citation coverage and output shape.
4. Enable per-project token and local limits. Confirm SQLite persistence and your external billing dashboard.
5. Gradually enable only one project, then roll out further while retaining a rollback toggle.
6. Remove duplicate code only after the new path passes reliability and security gates.

AI Core v1 does not automatically modify, deploy or migrate any of the existing application repositories.

## Search harness migration (C0 contract fixtures; v1.3.0 optional module)

The search panel plan separates three axes that must not be conflated: event contract majors H1/H2 (`contracts/search/v1` and `v2`), the NewsBar consumer path (old final-answer bridge versus incremental stream), and one run's visible evidence revisions V1/V2. The C0 fixtures in this repository are shared fictional inputs for both repositories and are not a migration of production traffic.

1. Keep `clients/swift/AICoreClient.swift` independently typecheckable. Starting with AI Core v1.2.0 (and extended in v1.3.0), the repository ships an optional embeddable SwiftPM library at the root `Package.swift` (product/module `AICoreSearch`, sources under `clients/swift/SearchHarness`, tests under `clients/swift/SearchHarnessTests`). Hosts integrate it by local package-path dependency from this repository; it is a library module with no standalone HTTP API or service, needs no Python service, AppKit or third-party packages, and the old single-file client remains unchanged. Do not invent an external registry URL dependency; pin the source release or package path in the host.
2. A host selecting a contract major must do so before sending the first request. Unsupported H2 falls back to H1 only before dispatch; an H1 event stream never accepts `evidenceFrozen`/`verifiedUnit`, and an H2 stream never accepts a version-1 event. Unknown major request versions (for example 3) are rejected without opening a new path.
3. H1 maps to the old NewsBar bridge and publishes only a final `complete`; H2 maps to a separate incremental consumer. Do not teach the old `switch` to guess H2 events, do not append after a final old list, and do not downgrade/re-send mid-run.
4. Request switches mirror `ModelCapabilities`; a switch is never inferred from another capability. Rollback switches act on the next submission: disable `canSealUnits` for independent sentences, `allowsOnlineTools` for networked tools, `nativeBatch` for native tools, or stop issuing the new request entirely. Hosts may only narrow `SearchBudgets`; budgets are not reset or shared away by this contract.
5. Fixtures are pinned by SHA-256 in `docs/COMPATIBILITY.md` and in both test suites. Each repository's CI reads only its checked-in fixtures. Replaying `cases.jsonl` proves fixture determinism and rejection behavior, not live provider, model or UI integration; unified build/integration verification and release approval remain separate gates.
6. `initialUsage` and host ledger behavior are deliberately outside these C0 fixtures; the ended `usage` object is the fixture-visible ticket count. The Swift runner and fixture consumer use the checked-in `API.swift`/`Evidence.swift` types (`query`, `protocolVersion` mapping from host-only request `version`, `SearchBudgets`, `ModelCapabilities`, `EvidenceView`, `VerifiedUnit`) without changing the pinned outer envelope. Event payload field names and `stage` values (`checking`, `reading`, `generating`, `supplementing`, `verifying`) mirror `API.swift`; the contract encodes `ended.payload.reason` as the plain string reason code (`success`, `noEvidence`, `interrupted`, and other closed constants) and `complete.answer` as the optional legacy points/conflicts object for H1, so any typed decoder must map `SearchEndReason.rawValue` explicitly. Verify the module from the repository root with `swift test -j 2 --no-parallel` and `swift build -c release -j 2`; the legacy client remains covered by `swiftc -typecheck clients/swift/AICoreClient.swift`. Fixture replay alone does not prove live provider, model or host UI integration.
