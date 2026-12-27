# AI Core v1.7.0 — Explicit image generation

## Install and check offline

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.7.0/blackkcold_ai_core-1.7.0-py3-none-any.whl
ai-core image capabilities
```

## Included

- [Generate one PNG](https://github.com/blackkcold/ai-core/blob/v1.7.0/docs/IMAGES.md) with the trusted Python Core or CLI through a single OpenAI Images adapter. This paid capability is disabled by default. It requires explicit approval, a separate positive image limit and a credential.
- Parse an image function proposal from a compatible text model for review. Chat keeps tool calls inert. Free chat grants no image budget.
- Exercise CLI guards and synthetic PNG dispatch on Linux and Windows. No live account, model quality or billing verification.

## Compatibility

HTTP, MCP, chat profiles and SDK routes are unchanged. No automatic URL downloads, arbitrary endpoints or new account requirement for existing functionality.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.7.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.7.0/LICENSE). Prior releases and third-party material retain their original terms.
