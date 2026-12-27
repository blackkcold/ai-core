# AI Core v1.17.0 — One file for independent capabilities

## Install and inspect offline

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.17.0/blackkcold_ai_core-1.17.0-py3-none-any.whl
ai-core capsule bundle-example --model llama3.2:latest
```

## Configure once

Save the example as UTF-8 app.json and run `ai-core capsule doctor app.json`. Omit --model and its value for a search and image declaration without chat. [Python, CLI and Node examples](https://github.com/blackkcold/ai-core/blob/v1.17.0/docs/BUNDLES.md) use the existing capability-specific paths.

The optional local preview adds no runtime dependency or new network permission. The host retains control of public query consent, paid image approval and separate budgets. Offline inspection cannot verify model or account availability. Tests use local and synthetic services.

For rollback, save the individual recipes from the array and use them with v1.16.1. Keep the database and intent IDs.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.17.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.17.0/LICENSE). Prior releases and third-party material retain their original terms.
