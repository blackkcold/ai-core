# AI Core v1.16.1 — Shared search cooldowns

## Install and inspect offline

In a Python 3.11+ virtual environment run

```sh
python -m pip install --no-deps https://github.com/blackkcold/ai-core/releases/download/v1.16.1/blackkcold_ai_core-1.16.1-py3-none-any.whl
ai-core capsule search-example
```

## Search admission

Search now honors HTTP-date and long delay-seconds without the old hour/day caps. A later shorter response cannot overwrite a longer deadline. The shared SQLite transaction rechecks the provider before spending quota. Requests already admitted may finish. No automatic retry or new dependency.

Use synchronized host clocks. Numeric waits round up to a whole second. A missing, malformed, zero or expired 429 delay keeps the defensive 60-second pause. Unrepresentable delays hold the provider at SQLite's maximum integer timestamp pending operator review. Check the source before any manual recovery. Model discovery retains its own cache policy.

Tested using synthetic HTTP errors. No live provider or account verification. Retain the state database on rollback to v1.16.0. Older writers can shorten waits, so upgrade all processes sharing a database.

[Checksums and rollback](https://github.com/blackkcold/ai-core/blob/v1.16.1/docs/DISTRIBUTIONS.md) · [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.16.1/LICENSE). Prior releases and third-party material retain their original terms.
