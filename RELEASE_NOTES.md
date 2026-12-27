# AI Core v1.11.0 — Offline price candidates and daily review

## Install and inspect locally

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.11.0/blackkcold_ai_core-1.11.0-py3-none-any.whl
ai-core pricing catalog
ai-core pricing list
```

The first command after installation displays six selected observations from OpenAI, DeepSeek, Gemini and OpenRouter. The second shows the unchanged reviewed rates used for quotes. Both run offline.

## Maintenance and compatibility

[Daily review](https://github.com/blackkcold/ai-core/blob/v1.11.0/docs/PRICING.md#candidate-review) uses a single public OpenRouter text page when due. Direct prices remain manual. Check source dates, scope and unknowns before proposing changes. No automatic rate updates, account checks, inference, payments or routing changes. Existing caches, SDKs and shadow usage remain compatible. Reinstall v1.10.0 to roll back the CLI.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.11.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.11.0/LICENSE). Prior releases and third-party material retain their original terms.
