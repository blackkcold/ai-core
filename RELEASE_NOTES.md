# AI Core v1.12.0 — Local virtual project budgets

## Install and inspect locally

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.12.0/blackkcold_ai_core-1.12.0-py3-none-any.whl
ai-core budget --help
```

## Explicit local controls

[Configure a project](https://github.com/blackkcold/ai-core/blob/v1.12.0/docs/BUDGETS.md) for non-streaming Ollama chat through the dedicated budget CLI or Python ProjectBudget. Reserve one unit plus the output cap. Settle from complete local usage, retain uncertain holds and inspect or correct an attempt locally.

Existing entry points remain independent. No automatic enforcement, provider pricing changes, payments or remote administration. Stop controlled traffic before downgrading to v1.11.0 and retain the database. Earlier versions cannot enforce these limits.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.12.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.12.0/LICENSE). Prior releases and third-party material retain their original terms.
