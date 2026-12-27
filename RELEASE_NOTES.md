# AI Core v1.8.0 — Offline access checks

## Install and inspect

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.8.0/blackkcold_ai_core-1.8.0-py3-none-any.whl
ai-core free-models --offline
ai-core free-models --provider openrouter --doctor
```

## Included

- Inspect [selected access conditions](https://github.com/blackkcold/ai-core/blob/v1.8.0/docs/ACCESS.md), provider sources, data policies, review dates and quota units offline. Doctor checks credential presence without exposing values. This does not verify an account or remaining quota.
- Keep local, public, zero-price, conditional and paid access separate. Cloudflare Workers AI appears for research only. No endpoint or automated routing was added.
- Exercise installed offline checks and independent image quota denial on Linux and Windows. No live inference or billing verification.

## Compatibility and safety

The default free-models command still discovers local runtimes. Gemini 2.5 Flash was removed from suggestions after deprecation. Existing Gemini model requests remain explicit and budgeted.

OpenRouter calls now accept only standard client function proposals. Provider-operated tool definitions are rejected before submission because they can trigger additional remote work and charges. Remove server tools before upgrading. Existing profile, search and image entry points remain available.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.8.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.8.0/LICENSE). Prior releases and third-party material retain their original terms.
