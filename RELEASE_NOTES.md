# AI Core v1.4.0 — Command Code, embedded Python Core, signed model catalog

## Included

- **Command Code Provider API:** explicitly enabled Chat Completions, stable conversation-scoped session ID in streaming and non-streaming requests, official inbound agent-header aliases for the authenticated HTTP gateway, CLI support, generated integration examples and Docker Compose configuration. The official GOAT/Pro/Max enforcement time is December 23, 2026 at 23:59 UTC; omitted local IDs get an independent UUID. Invalid supplied values are rejected before dispatch. No automatic routing, unrelated-provider header forwarding or partial-stream replay.
- **Embedded Python Core:** in-process chat, stream and models entry points reuse the same gateway, quota and transport behavior. Existing HTTP/MCP and language clients remain supported.
- **Signed online model metadata:** optional Ed25519 verification with host-controlled pinned URL/key, persistent rollback and equivocation protection, and bundled/last-good offline fallback. Metadata is advisory and cannot configure routes, spend, credentials or code.

## Compatibility and verification

This release preserves the v1 HTTP/MCP API, default local-first behavior and zero ordinary-cloud-call budget. Command Code's Responses, Messages, image generation and System One remain outside this adapter. No real provider credentials, paid inference, downstream deployment or production catalog endpoint/key were used. The GitHub release workflow publishes only after Python matrix, native Swift/SwiftPM, TypeScript, Kotlin and container checks pass.

See [integration documentation](docs/INTEGRATION.md) and [Command Code's official contract](https://commandcode.ai/docs/provider#session-id). MIT licensed.
