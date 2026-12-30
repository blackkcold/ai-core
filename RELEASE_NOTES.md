# AI Core v1.19.0 — Gemini usage and model evidence

Native Gemini chat and SSE now expose optional `gemini_metadata`. Hosts can distinguish the requested model from the provider-reported version and inspect total, thought, cached and tool prompt tokens without guessing from the visible answer.

[Read the field and streaming semantics](https://github.com/blackkcold/ai-core/blob/v1.19.0/docs/INTEGRATION.md#gemini-response-evidence). Legacy counters, routing, price tables and budget rules remain unchanged. Tests used synthetic responses. No provider invoice was verified.

## Install and roll back

[Verify the release files](https://github.com/blackkcold/ai-core/blob/v1.19.0/docs/DISTRIBUTIONS.md#offline-checks) before installing in a clean Python 3.11+ virtual environment.

```sh
python -m pip install --no-index --no-deps ./blackkcold_ai_core-1.19.0-py3-none-any.whl
ai-core providers
```

Switch back to your previous v1.18.0 environment to roll back. No state migration is needed.
