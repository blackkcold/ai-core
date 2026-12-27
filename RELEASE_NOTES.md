# AI Core v1.16.0 — Reviewed image proposals

## Install and inspect offline

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.16.0/blackkcold_ai_core-1.16.0-py3-none-any.whl
ai-core capsule image-example
```

## An explicit bridge for text models

[Review an image proposal](https://github.com/blackkcold/ai-core/blob/v1.16.0/docs/IMAGE-CAPSULE.md) from a complete tool-capable chat reply in Python or submit separately reviewed text through the CLI. Keep image bytes separate from the receipt. The capsule protects one stable project and request ID from repeated dispatch in a durable database.

Generation remains disabled by default. The existing image route is metered and requires explicit paid approval, a separate daily attempt limit and credentials. There is no automatic tool execution, new remote API or runtime dependency. Synthetic tests cover the adapter and recovery. Actual billing and account availability remain unknown.

Retain the database when rolling back to v1.15.0. Direct image callers share the quota but cannot enforce capsule IDs.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.16.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.16.0/LICENSE). Prior releases and third-party material retain their original terms.
