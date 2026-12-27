# Virtual journal measurements

2026-12-27, isolated Linux cloud worker, AMD EPYC 9V74 reported by the guest,
9 visible CPUs, about 9.7 GiB visible RAM, tmpfs, Python 3.12.16 and SQLite
3.55.0. SQLite defaults with a 10 s busy timeout, no application retry or
durability tuning. Synthetic ledger operations only. No model, internet or
monetary settlement. These numbers cannot predict disk, inference or end-user
latency.

Run `python -m ci.budget_bench` in the checkout. For the baseline copy the
same benchmark file into ci/ in a clean v1.12.0 checkout. Compare the
[baseline](budget-before.jsonl) and [candidate](budget-after.jsonl).
Each line is one independent run. Arrays give success count followed by p50,
p95 and maximum milliseconds (nearest rank). Error keys instead count failed
calls and their durations. SQLite internal busy-handler sleeps are included
in latency and were not individually counted.

Each run starts with a fresh v1.12 journal of 0, 10,000 or 100,000 committed
events. Projects split history 80/20 with reserve, dispatch, settle and a
reversal every third attempt. init_ms covers first budget opens and status
of both projects including migration. Worker connections open with fresh
SQLite page caches against warm filesystem data. Their first operations
are included. No OS cold-cache measurement or cache flush. Two runs per
combination. Single writer runs 50 attempts. Concurrent runs start two
writers on A, one on B (50 each), and a fourth process polling A 50 times
with 2 ms pauses. Polls can finish before writers. Throughput counts completed
attempts over the writers' elapsed interval including contention. A successful
attempt commits three transactions. Check both projects against journal sums,
expected usage and zero residual holds. A failed operation is never retried.

## Concurrent results

Milliseconds below are p50 / p95. Each row preserves one trial.

| Events | Version | Reserve | Settle | Status | B reserve | Completed/s | Busy |
|---:|---|---|---|---|---|---:|---:|
| 0 | 1.12 | 0.098 / 0.539 | 0.094 / 0.561 | 0.453 / 5.777 | 0.079 / 0.517 | 1304.7 | 0 |
| 0 | 1.12 | 0.077 / 0.640 | 0.067 / 0.634 | 0.356 / 9.707 | 0.060 / 0.720 | 1308.5 | 0 |
| 0 | 1.13 | 0.076 / 1.235 | 0.080 / 0.630 | 0.229 / 2.017 | 0.064 / 1.171 | 1488.4 | 0 |
| 0 | 1.13 | 0.096 / 0.662 | 0.100 / 0.425 | 0.213 / 3.402 | 0.070 / 0.794 | 1400.3 | 0 |
| 10000 | 1.12 | 2.715 / 6.577 | 2.022 / 5.377 | 4.951 / 15.672 | 0.630 / 2.150 | 127.6 | 0 |
| 10000 | 1.12 | 2.227 / 5.334 | 1.732 / 4.059 | 4.998 / 11.321 | 0.587 / 2.704 | 141.5 | 0 |
| 10000 | 1.13 | 0.103 / 2.184 | 0.104 / 1.350 | 0.248 / 3.748 | 0.083 / 2.150 | 1060.0 | 0 |
| 10000 | 1.13 | 0.098 / 1.231 | 0.099 / 1.254 | 0.255 / 2.487 | 0.095 / 1.343 | 968.4 | 0 |
| 100000 | 1.12 | 32.178 / 68.570 | 24.724 / 46.264 | 85.527 / 171.497 | 12.786 / 21.690 | 12.0 | 2 |
| 100000 | 1.12 | 32.430 / 86.217 | 25.678 / 70.007 | 67.563 / 227.671 | 10.839 / 29.727 | 10.1 | 0 |
| 100000 | 1.13 | 0.100 / 0.580 | 0.105 / 0.458 | 0.217 / 1.802 | 0.101 / 0.513 | 1322.8 | 0 |
| 100000 | 1.13 | 0.105 / 1.475 | 0.101 / 1.294 | 0.258 / 3.467 | 0.079 / 1.475 | 851.5 | 0 |

At 100,000 events one v1.12 run lost a reservation and a poll to SQLITE_BUSY.
The other completed all operations but its longest reservation took 8.83 s.
Both newer trials completed all attempts with maximum reserve below 82 ms.
No SQLITE_LOCKED or balance failures occurred. Two trials cannot guarantee
fairness. SQLite still serializes writers across projects.

The new indexes avoid a project scan on the attempt lookup. Trigger updates,
consistency checks and migration have costs. On empty journals some p95
latencies rose. At 100,000 events first opens took 237–404 ms including
migration compared with 71–106 ms previously. Steady-state work still depends
on outstanding holds, historical overruns and, for status, limit increases.
The fixture stresses closed history. It does not model huge unresolved queues.
