# AI Core v1.9.0 — Offline quotes and shadow usage

## Install and inspect

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.9.0/blackkcold_ai_core-1.9.0-py3-none-any.whl
ai-core pricing list
ai-core billing usage --tenant demo
```

## Scope

- [PriceBook and shadow usage](https://github.com/blackkcold/ai-core/blob/v1.9.0/docs/PRICING.md) support offline quotes for selected global USD text tiers of gpt-6.2-sol and deepseek-flash. Missing or expired rates remain unknown.
- Trusted Python integrations can explicitly record idempotent project events with frozen rates and separate provider-reported amounts. Existing requests are not captured automatically. No balances, payments, historical backfill or invoice reconciliation.
- Operators can explicitly refresh OpenRouter text model candidates. A shared local database limits discovery to one attempt per 24 hours with backoff. Candidate data cannot change routing or billing.

## Compatibility

Existing dispatch budgets, SDKs, HTTP and MCP remain unchanged. Offline tests use synthetic usage and metadata. No live inference, entitlement or invoice verification.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.9.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.9.0/LICENSE). Prior releases and third-party material retain their original terms.
