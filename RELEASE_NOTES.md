# AI Core v1.14.1 — MCP tool error compatibility

## Install and inspect locally

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.14.1/blackkcold_ai_core-1.14.1-py3-none-any.whl
ai-core capsule example --model llama3.2:latest
```

## Recoverable tool errors

Modern MCP 2026-07-28 clients now receive `resultType: "complete"` and server metadata with handled `isError: true` tool results. Legacy results and protocol errors keep their previous shape. No state migration or new runtime dependencies. Reinstalling v1.14.0 restores the missing discriminator bug.

[Reproduce the installed CLI, Node, Python and TypeScript probes](https://github.com/blackkcold/ai-core/blob/v1.14.1/docs/INTEROP.md). Capsule execution remains local and explicitly budgeted. HTTP Chat Completions supports a subset. The SDK probes use simulated providers.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.14.1/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.14.1/LICENSE). Prior releases and third-party material retain their original terms.
