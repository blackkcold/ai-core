# AI Core v1.14.0 — Private chat capability preview

## Install and inspect locally

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.14.0/blackkcold_ai_core-1.14.0-py3-none-any.whl
ai-core capsule example --model llama3.2:latest
```

## A local recipe and an execution receipt

[Start from an empty directory](https://github.com/blackkcold/ai-core/blob/v1.14.0/docs/CAPSULE.md). Plan offline with zero requests. Bind an explicit local virtual budget and invoke one exact Ollama model from Python or CLI. Keep the receipt separate from the answer. A missing final usage report leaves a hold for review.

The preview requires an independently installed trusted local model. No automatic download, fallback, payments or remote administration. Profile v1 and HTTP/MCP are unchanged. Keep the database when rolling back to v1.13.0. Earlier versions cannot read capsule recipes.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.14.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.14.0/LICENSE). Prior releases and third-party material retain their original terms.
