# AI Core v1.19.1 — MCP tool inventory compatibility

The [MCP 2026-07-28 specification](https://modelcontextprotocol.io/specification/2026-07-28/changelog) requires cache hints on tool listings. Modern `tools/list` results now include `ttlMs: 0` (immediately stale) and `cacheScope: "private"` (same authorization context only). The tool inventory, legacy listing, discovery hints and tool permissions are unchanged.

Offline stdio checks cover discovery, initialization, listing and static provider inspection. No inference or live account access is required.

## Installation

[Verify the release files](https://github.com/blackkcold/ai-core/blob/v1.19.1/docs/DISTRIBUTIONS.md#offline-checks) before installing in a clean Python 3.11+ virtual environment.

```sh
python -m pip install --no-index --no-deps ./blackkcold_ai_core-1.19.1-py3-none-any.whl
ai-core providers
```

Restart the host's stdio process to pick up the new version. To roll back, switch to the previous v1.19.0 environment and restart. No state migration is required.
