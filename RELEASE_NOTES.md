# AI Core v1.5.1 — Installable Python distributions

## Install

With Python 3.11 or newer in a virtual environment, run this command on Windows, Linux or macOS.

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.5.1/blackkcold_ai_core-1.5.1-py3-none-any.whl
```

Run `ai-core search-providers` to check the local registry without making a provider call. The optional signed catalog verifier still requires the signed-catalog extra.

## What's changed

- This release adds a universal Python wheel, a Python source distribution, BUILD.json and SHA256SUMS. Linux and Windows test installation, CLI, MCP and in-process search with synthetic records. Release CI downloads the published files for comparison.
- Build metadata now uses the SPDX expression `LicenseRef-MITNC-1.0` and includes the original LICENSE. Building from source requires setuptools 77.0.3 or later.
- Fix service startup with explicit SQLite `:memory:` on Windows. That setting now uses a transient ledger across platforms. For production, keep a durable state path to preserve quotas between restarts.
- Existing search, chat, gateway and SwiftPM interfaces and budget defaults are unchanged. No provider account, new runtime dependency or production deployment is required.

## Verification and rollback

[Check the downloaded files or reinstall a prior version](https://github.com/blackkcold/ai-core/blob/v1.5.1/docs/DISTRIBUTIONS.md). SHA-256 checks file integrity. The build record identifies the source commit and workflow run. Neither is a digital signature or independent attestation.

[MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.5.1/LICENSE) applies to original project material. Earlier releases and independently licensed components retain their own terms.
