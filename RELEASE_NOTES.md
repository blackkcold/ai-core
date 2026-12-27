# AI Core v1.15.0 — Public search as an independent capability

## Install and plan offline

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.15.0/blackkcold_ai_core-1.15.0-py3-none-any.whl
ai-core capsule search-example
```

## Search with explicit permission

[Configure a Wikipedia recipe](https://github.com/blackkcold/ai-core/blob/v1.15.0/docs/SEARCH-CAPSULE.md) for Python, CLI or the Node example. The trusted host authorizes a public query, selects a request ceiling and receives deduplicated citations plus a separate evidence receipt. Each invocation can attempt at most one English Wikipedia GET. Result caching is off by default.

No daemon, chat model or new runtime dependencies. Private chat remains separate. Existing provider-wide quotas and cooldowns apply. No HTTP or MCP capsule access. Tests use synthetic results. Review Wikimedia terms before use.

Reinstall v1.14.1 with the same database to roll back. Earlier clients cannot run search recipes. No schema migration is required.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.15.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.15.0/LICENSE). Prior releases and third-party material retain their original terms.
