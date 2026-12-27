# Virtual budget experiment

Run `python -m unittest discover -s tests -p 'test_synthetic_reservations.py' -v`.
The [executable model](../tests/test_synthetic_reservations.py) uses two
fixture projects with 100 abstract units each and temporary SQLite storage.
It has no runtime switch. Neither credits nor USD map to these units.

Each committed event preserves available + held + used = 100 with no
negative component. BEGIN IMMEDIATE serializes independent connections.
Project, synthetic attempt and operation identify one event. Identical
replays return its original deltas without applying them again. A different
amount conflicts. A rejected transition writes nothing.

| Evidence in the fixture | Operation | Change |
|---|---|---|
| New attempt with a positive limit | reserve | Move available units to held |
| Interrupted stream or unclear dispatch | uncertain | Retain the hold until resolved |
| Confirmed no liability | release | Return the entire hold |
| Verified final amount including explicit zero | settle | Remove hold, add actual usage, return excess or take the shortfall from available |
| Confirmed full correction after settlement | reverse | Append an offset of the settled usage |

If an overage cannot fit, the transaction fails and the hold remains.
The fixture retries only after explicit resolution. It does not model debt,
partial adjustments, invoices or pricing. A timeout alone never releases a
hold. A prior release or reversal closes the attempt.

## Options requiring a separate decision

1. Keep dispatch counters and optional shadow observation unchanged.
   This is the current production behavior.
2. Offer an opt-in advisory project ceiling. Show pending exposure and
   unknowns separately. Avoid blocking calls or combining router credits
   with BYOK costs. Decide visibility, retention and who can set limits.
3. Consider hard limits only for routes with enforceable upper bounds.
   Require trusted project identity, frozen reviewed rate and currency,
   bounded output and auxiliary costs, atomic multi-worker authorization,
   durable dispatch correlation and reconciliation. Reject unknown exposure
   before dispatch under that policy. Escalate post-dispatch excess for
   independent review without losing evidence of the amount owed.

Before either new option ships, agree on scope, reset windows, overage and
expiry policy, invoice authority and rollback. Exercise duplicate final
events, outage recovery and reconciliation against authorized test records.
Any enforcement needs explicit approval and must preserve existing paid
provider restrictions. Disabling future reservations must preserve open
holds for review. Payments, transfers and resale remain outside this plan.
