# AI Core v1.10.0 — OpenRouter shadow usage

## Install and inspect locally

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.10.0/blackkcold_ai_core-1.10.0-py3-none-any.whl
ai-core billing usage --tenant local
```

## Optional observation

[Enable capture](https://github.com/blackkcold/ai-core/blob/v1.10.0/docs/PRICING.md#openrouter-observation) with AI_CORE_CAPTURE_OPENROUTER_USAGE=1 before starting the gateway or CLI. It is off by default. Only an already authorized OpenRouter chat can create an observation. Normal provider charges may still apply to those requests.

- Read token details and decimal costs from the existing JSON or final stream response. No additional HTTP requests.
- Keep router credits, BYOK and upstream amounts separate. Never infer USD invoices or alter dispatch limits.
- Incomplete or ambiguous streams remain unresolved. No prompts, keys or response bodies enter the shadow ledger.

## Compatibility

The optional local outcome is additive. Existing chat responses, project isolation and usage counters remain unchanged. Unset the flag and restart to disable. Tests use synthetic provider responses without real accounts, live costs or invoice verification.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.10.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.10.0/LICENSE). Prior releases and third-party material retain their original terms.
