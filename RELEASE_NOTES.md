# AI Core v1.13.0 — Virtual budget journal performance and audit

## Install and inspect locally

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.13.0/blackkcold_ai_core-1.13.0-py3-none-any.whl
ai-core budget audit --help
```

## Upgrade and recovery

[Back up the stopped database](https://github.com/blackkcold/ai-core/blob/v1.13.0/docs/BUDGETS.md#journal-maintenance-since-v113) before upgrading. First budget open replays existing projects under one write transaction. SQLite then maintains totals and outstanding holds alongside journal inserts, including v1.12 writes. Use the offline audit command to compare them. Rebuild only after verifying the source journal.

[Measurements](https://github.com/blackkcold/ai-core/blob/v1.13.0/docs/BUDGET_BENCH.md) cover synthetic ledger activity. No change to opt-in scope, provider routing, virtual units or payment behavior. For rollback, stop workers, audit and retain the database when reinstalling v1.12.0.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.13.0/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.13.0/LICENSE). Prior releases and third-party material retain their original terms.
