# Multi-provider extension plan

This document records the implementation sequence for the provider work on the local `codex/desktop-ai-providers` branch. It contains no account credentials or application-specific data.

## Phase 1 — Provider contracts

- Preserve the existing v1 gateway and registered provider IDs.
- Correct OpenCode Zen and Go model-list endpoints and use the official OpenAI-compatible inference routes.
- Add Tencent TokenHub with documented regional endpoints and API model discovery; add Ark model discovery only where its official endpoint is stable.
- Add GitHub Copilot as a distinct `copilot-cli` adapter that calls the official non-interactive CLI; never implement an undocumented Copilot HTTP protocol.
- Publish non-secret provider capability metadata and document manual model entry whenever a stable list is unavailable.

## Phase 2 — Model discovery and reasoning metadata

- Discover models only on an explicit catalog request, cache by provider and credential fingerprint, coalesce concurrent refreshes, and return a usable stale cache after upstream failures.
- Keep model IDs user-selectable and manually enterable. Catalog presence does not assert account entitlement.
- Carry only verified per-model reasoning levels into the normalized response. Map the gateway's existing `reasoning_effort` field to the provider's documented wire field; reject an unsupported level rather than silently sending it.

## Phase 3 — Chat routing, budgets, and clients

- Preserve chat request/response, SSE normalization, tool-call data, authentication, and local/free-versus-metered defaults.
- Require an explicit exact model for paid provider calls. Keep local inference keyless and the keyed OpenRouter free route explicitly identified.
- Require a stable session ID for OpenCode Go; run Copilot CLI with a temporary isolated configuration directory, non-interactive prompt, no tools/MCP, bounded time, no shell interpolation, and no streaming claim.
- Update the existing Python, TypeScript, Swift, and Kotlin client contracts only where new optional fields or capability data require it. Keep the API backward compatible.

## Phase 4 — Documentation and bounded validation

- Update provider, integration, security, compatibility, and release-manifest docs without changing the version or publishing a release.
- Add offline mock coverage for new endpoint shapes, reasoning mappings, refresh coalescing/stale fallback, Copilot argument safety, and existing streaming/quota invariants.
- Run offline checks only; do not probe model accounts or trigger billable inference. The approved pull request must contain generic provider changes only; the maintainer controls merge and release separately.
