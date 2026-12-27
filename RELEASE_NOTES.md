# AI Core v1.6.0 — Operator chat profiles

## Install and check

With Python 3.11 or newer in a virtual environment, run the following in a fresh directory using a UTF-8 shell. On Windows PowerShell 5.1 replace the second command with `ai-core profile example | Set-Content -Encoding utf8 profile.json`.

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.6.0/blackkcold_ai_core-1.6.0-py3-none-any.whl
ai-core profile example > profile.json
ai-core profile validate profile.json
```

The example starts disabled. [Configure a local model and run doctor](https://github.com/blackkcold/ai-core/blob/v1.6.0/docs/PROFILES.md) before sending a prompt. Validation and doctor do not call providers.

## Included

- Use one local JSON file with the CLI or Python to select a provider, exact model, region and attempt budget for a single text turn. A trusted compatible local server can implement the existing LM Studio interface.
- The registry controls endpoints, protocols and environment credential references. Profile quotas supplement existing global limits. Metered inference remains off by default.
- Linux and Windows exercise the installed CLI with a synthetic loopback server. This checks behavior without evaluating live provider access or model quality.

## Compatibility and verification

There is no automatic profile discovery, new HTTP or MCP route, arbitrary endpoint override, external plugin or account requirement for local use. Server operators must verify that their local process does not relay requests to paid services. Existing clients and SwiftPM remain available.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.6.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.6.0/LICENSE). Earlier releases and third-party material retain their original terms.
