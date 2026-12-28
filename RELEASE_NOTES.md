# AI Core v1.18.0 — Shared signed catalog refresh

## Install and inspect offline

In a Python 3.11+ virtual environment run

```sh
python -m pip install "cryptography>=46"
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.18.0/blackkcold_ai_core-1.18.0-py3-none-any.whl
python -c "from aicore.catalog_snapshot import SignedCatalog"
```

## Opt-in display metadata

[Use the existing host API](https://github.com/blackkcold/ai-core/blob/v1.18.0/docs/INTEGRATION.md#optional-online-model-metadata-separate-from-routing) with a pinned key and trusted HTTPS source. Offline reads send zero requests. Explicit refreshes share one request per scope and interval in a common SQLite file. Concurrent or early calls return immediately with status deferred and local data. The default interval is one hour. A failed request can extend the wait.

A conditional 304 counts as a request. Local age is separate from successful revalidation. Schema v1 has no signed expiry. No production source, background task, credentials or model access are enabled. The optional verifier is unchanged. Tests use synthetic signed data and loopback.

Keep the database on rollback to v1.17.0. Older writers can still fetch per call and cannot coordinate with new ones. Upgrade all refreshers for the shared request bound.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.18.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.18.0/LICENSE). Prior releases and third-party material retain their original terms.
