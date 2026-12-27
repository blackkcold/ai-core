# Local virtual project budgets

Use this for a trusted host with a local Ollama installation. Only
`ProjectBudget.chat` and `ai-core budget chat` enforce this ceiling.
For an application that promises a hard cap, bind its project and database
on the host and expose only that method. Never forward operator commands
or accept project names from callers. Protect the database directory with
OS permissions. Anyone who can run arbitrary CLI commands or edit the DB
can bypass a local policy.

Ordinary chat, Core, profiles, streams, HTTP, MCP, SDKs, search, images and
other providers retain their previous behavior. No global switch, endpoint
or automatic fallback exists. No payment, currency, vendor price, candidate
list or shadow charge participates. No server bill is bounded.

## One project

Choose an exact installed tag from a trusted loopback Ollama server.
Replace the example tag before running. The first two commands work offline.
Use the same persistent AI_CORE_STATE_DB path for every process. Its default
is relative to the working directory, so set an absolute path in production.

```sh
ai-core budget configure --project reader --model llama3.2:latest --ceiling 500 --max-output 128
ai-core budget status --project reader
echo hello | ai-core budget chat --project reader --attempt job-1 --max-output 64 --prompt-stdin
ai-core budget status --project reader --attempt job-1
```

Equivalent embedded use in a separate example database

```python
from contextlib import closing
from aicore.budget import ProjectBudget
from aicore.store import Store

with closing(Store("reader.sqlite3")) as store:
    budget = ProjectBudget(store, "reader")
    budget.configure("llama3.2:latest", ceiling=500, max_output=128)
    print(budget.chat("job-1", "hello", max_output=64))
    print(budget.status("job-1"))
```

The frozen local-chat-v1 policy counts one completed call plus one unit
per generated token. It deliberately measures output and calls only.
A maximum of 64 reserves 65 units before local validation. If the final
response reports 12 generated tokens, settlement consumes 13 and frees 52.
Even an explicit zero output consumes one. The project ceiling is cumulative
(1 to 1,000,000,000 units). Require a positive output maximum up to 8192.
Model and maximum are immutable. Repeating initial configuration cannot reset
usage. To increase the ceiling explicitly with a known previous value run

```sh
ai-core budget raise-limit --project reader --previous 500 --ceiling 750
```

Only a fixed loopback tags check and a single non-streaming chat POST are
supported. No auto selection, cloud proxy, tool, custom endpoint, retries,
environment HTTP proxy or redirects. Keep Ollama under operator control.
Local tags alone cannot attest the daemon or prevent a malicious replacement.

## Recovery

Use opaque, unique attempt IDs per project. Never put credentials or personal
data in identifiers or model names. The journal stores identifiers, units,
operations and times. Prompts and completions are excluded. Existing model
cache and usage tracking still apply. SQLite BEGIN IMMEDIATE protects
reservations across workers. No database transaction spans inference.
A reused ID always refuses a new dispatch, including after release. Inspect
history before any retry. Responses are never replayed.

Stop all project workers before manual recovery. Verify the evidence
independently. Never release an in-flight request. The following commands
illustrate separate cases, each requiring operator confirmation.

```sh
ai-core budget release --project reader --attempt never-sent --confirmed
ai-core budget settle --project reader --attempt verified-12-tokens --units 13 --confirmed
ai-core budget reverse --project reader --attempt corrected --confirmed
```

- Reserve without dispatch can be released after confirming the worker
  stopped. Normal preflight rejection releases automatically.
- Dispatch without settlement means possible execution. Interruptions,
  database failures, missing or invalid counts, malformed responses and
  incomplete results retain the hold indefinitely. Release only with proof
  of no execution. Otherwise settle using verified total virtual units.
- An output overrun records the higher exposure and blocks new work.
  Availability can be negative. Investigate the server, raise the ceiling
  explicitly if justified and confirm settlement for the exact reported
  amount. Counts outside 0 through 999999 require independent investigation.
- Reverse a verified settled error in full. Compensation appends a new
  event. Identical corrections are idempotent and conflicting ones fail.

To disable, stop this entry point. Resolve pending attempts, back up the
closed DB and keep it through downgrade. v1.11.0 ignores the added tables
and cannot enforce budgets. Keep controlled traffic stopped until reinstated.

## Journal maintenance since v1.13

Before upgrading, stop workers and back up the closed database. The first
budget open takes a SQLite write lock to replay all projects and build
derived tables and indexes in one transaction. Reserve disk space for the
indexes and rollback journal. Test this once on a copy before busy traffic.
The old journal and policy columns stay intact. Existing v1.12 inserts also
fire the new SQLite triggers. A read-only status transaction sees a consistent
snapshot after initialization. Writers still use BEGIN IMMEDIATE.

```sh
ai-core budget audit --project reader
```

This checks event sequences within each attempt and compares reconstructed
hold details, totals and the last sequence with derived state. The cheap
dispatch checks use a redundant arithmetic check, latest sequence, trigger
definitions and outstanding hold sum. They do not replay closed history.
An audit is local consistency evidence only. Neither it nor the arithmetic
check authenticates files against a malicious database owner.

Stop traffic on a mismatch. Preserve the original and verify the journal
against a known good backup. Only for a trusted intact journal with damaged
derived rows, run on an isolated copy

```sh
ai-core budget rebuild --project reader --confirmed
ai-core budget audit --project reader
```

Rebuild replaces that project's derived rows, leaving events and limits alone.
An interrupted migration rolls back. Missing triggers, structural damage,
inconsistent source events or suspected data loss require offline investigation
and restoration from trusted records. Never reset holds or create an empty
replacement to unblock dispatch. To downgrade to v1.12, quiesce traffic, audit
and keep the migrated database including triggers. Re-audit after upgrading.
v1.12 still scans history. Versions earlier than v1.12 cannot enforce budgets.

See [benchmark data and limitations](BUDGET_BENCH.md).
