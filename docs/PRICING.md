# Offline prices and shadow usage

This release adds trusted Python and CLI tools. It does not charge users,
move funds, enable providers or change dispatch limits. No HTTP or MCP
billing surface exists. Access evidence describes eligibility separately.
Neither the signed model display catalog nor discovery controls prices.

## Quote without a network connection

```sh
ai-core pricing list
ai-core pricing quote --provider openai --model gpt-6.2-sol --tier standard --input 1000 --cache-read 100 --cache-write 0 --output 100
ai-core billing usage --tenant demo
```

Revision 1 estimates USD 0.00281 for the example during its review window.
900 uncached input tokens cost 0.0018, 100 cached tokens cost 0.00001 and
100 output tokens cost 0.001. Quotes outside the window return unknown with
null amount and exit 2. The list includes historical windows. Check
effective_from (inclusive) and expires (exclusive) against as_of in UTC.

[PriceBook v1](../aicore/pricebook.json) has an integer revision, explicit
units_per_rate and rows validated by [pricing.py](../aicore/pricing.py).
Prices use decimal strings per million tokens or per request, image or
tool invocation. Usage uses nonnegative integers up to 10^12 per meter.
The calculation uses 64 decimal digits with no invoice rounding. A rate
has at most 12 integer and 18 fractional digits. Unknown rates are null.

Match provider, exact model, capability, tier, region and currency. No alias
or FX conversion. Initial coverage is global USD text chat only. No account
discounts, regional overrides, multimodal tokens or composite fees are inferred.
The review window starts on the project's verification date, not a claim about
historical vendor pricing. Refresh by reviewing official sources, appending
nonoverlapping intervals and incrementing revision in a tested PR. Never extend
a window solely because the model ID still exists.

- [OpenAI pricing](https://developers.openai.com/api/docs/pricing) lists standard
  rates for gpt-6.2-sol. More than 272000 input tokens including cached tokens
  selects the long rate for the whole request. The two cache write durations
  have different rates so the generic cache_write meter remains unpriced.
- [DeepSeek pricing](https://api-docs.deepseek.com/quick_start/pricing) lists
  deepseek-flash peak and off-peak rates. Supply the actual tier. Weekday UTC
  windows have Chinese public holiday exceptions. Do not guess from local time.
- Chat requires input, output, cache_read and cache_write. Input includes both
  disjoint cache subsets. Output includes any separately reported reasoning
  subset. Declare an optional meter only when it applies. When separately
  rated reasoning is known, include its count in output and also in reasoning.
  Unknown splits must remain unresolved. Never conflate a storage duration,
  token count and cache write. A positive unpriced meter prevents a total.
  Requests, tools and images are supported dimensions with synthetic tests.
  No official image or tool rate has been enabled.

## Trusted integration

Shadow events are opt-in. By default existing requests do not create them.
Avoid manually recording a request already observed by the OpenRouter option. Use a trusted tenant and opaque event ID.
Only pass the supported counters. Never use prompts, credentials, account
numbers or provider payloads as identifiers. Use one durable AI_CORE_STATE_DB.
The following example simulates a terminal report without calling a model.

```python
from aicore import Settings
from aicore.billing import ShadowLedger
from aicore.pricing import Route
from aicore.store import Store

store = Store(Settings.from_env().state_db)
try:
    ledger = ShadowLedger(store)
    route = Route("openai", "gpt-6.2-sol", "standard")
    if ledger.begin("demo", "example-001", route):
        usage = dict(input=1000, output=100, cache_read=100, cache_write=0)
        print(ledger.finish("demo", "example-001", "success", usage))
finally:
    store.close()
```

Begin before dispatch to freeze eligible price rows and revision. False
means the same tenant already registered the event. Do not dispatch again.
Finish once with success, failed or cancelled. Repeating an identical outcome
is safe. Conflicting repeats fail. Unfinished events remain pending. For
streaming use terminal totals once, never sum cumulative chunks. On missing
terminal usage omit usage. Partial or failed work does not imply zero cost.
An optional reported_usd decimal string records an explicit provider-reported
USD amount separately. Neither value is authoritative. Only reconciliation
with a real invoice could establish final spend.

The local usage command reads the newest 100 events for the requested
tenant. It is not an authentication boundary. Restrict database access
to trusted operators. Historical llm_usage lacks frozen prices and complete
counter splits. No backfill or balance changes occur.

## OpenRouter observation

An operator may set `AI_CORE_CAPTURE_OPENROUTER_USAGE=1` before starting an
environment-configured process. Restart to apply. No other value enables it.
For embedded Python, pass `Settings(capture_openrouter_usage=True)` to Core
with your normal settings, or explicitly use `Settings.from_env()`. Use
`ai-core billing usage --tenant local` in the same trusted environment and
database after an already authorized chat. Change the tenant to your project
when applicable. Reading the ledger never sends an inference request.

The observer applies only after an existing free or metered OpenRouter chat
reservation, including automatic selection and operator profiles. It reuses
the dispatch ticket as the local event ID. Each separately dispatched retry
is a new attempt. Concurrent sessions never share stream accumulators.
Request fields, catalogs and prompts cannot switch this option on. Other
providers and image generation are outside this capture path. Existing
project authorization, request budgets and HTTP/MCP output stay unchanged.

[OpenRouter usage accounting](https://openrouter.ai/docs/cookbook/administration/usage-accounting)
and the [Chat Completions reference](https://openrouter.ai/docs/api_reference/overview)
describe the source fields. The local outcome adds an openrouter object
(version 1). No table migration or historical recomputation is needed.

- router_credits records usage.cost as a decimal string. An explicit zero
  is preserved. Missing costs stay null. is_byok is true, false or null.
- upstream_inference_cost records the reported upstream number separately.
  upstream_unit remains null because this adapter cannot verify a currency
  for that field. [BYOK](https://openrouter.ai/docs/guides/overview/auth/byok)
  may involve a separate upstream account and router fees. Do not add the
  fields or infer a USD amount. The snapshot names the requested router
  model and the observed tier. Its USD quote remains unknown even when
  credits are reported. No fallback model identity or invoice is inferred.
- Input and output are the reported prompt and completion totals.
  Cache reads and writes are input details and reasoning is an output
  detail. Missing details are omitted, never inferred as zero or added to
  the totals. No independent cost is derived from these counters.
- Check openrouter.state. Only observed means a validated report was
  available. A successful transport can still yield missing, invalid,
  incomplete or ambiguous accounting. Streaming requires one final usage
  chunk with finish evidence and a following [DONE]. Duplicate reports,
  contradictory finish reasons, incomplete streams, invalid counters,
  deferred multi-turn summaries and malformed prices are not settled.
  Cancelled or failed attempts remain unresolved. Close abandoned streams.
- The standard decoder reads decimal numbers directly from the original
  JSON, independently of the public response decoder. Custom transports
  must supply exact Decimal or integer charges. Float-only reports are
  rejected. Amounts have at most 12 integer and 32 fractional digits.
- Observation is best effort and adds no HTTP requests. A storage failure
  may leave a pending or absent event with a generic warning. There is no
  retry or reconciliation. Use opaque project and model identifiers.
  No prompt, reply, provider response ID, raw packet or key is copied into
  the shadow ledger. Protect the local database and manage retention.
- To disable, unset the flag and restart. v1.9.0 can read the additive JSON
  through the local billing command. Keep the database across rollback.

## Low-request discovery and daily review

An operator can run the following from a daily maintenance job with a fixed
database path. No schedule or vendor account is provisioned by the package.

```sh
ai-core pricing refresh
ai-core pricing candidates
```

Only refresh can send a request. The [OpenRouter metadata API](https://openrouter.ai/docs/api_reference/models)
provides a public bulk list. One HTTP GET at most per rolling 24 hours per
shared database, reserved transactionally before I/O. Multiple databases
do not coordinate. The fixed request selects text output and limit 1000.
A full page, next link, count mismatch, duplicate identity, error, oversized
body or conflicting schema rejects the update. No pagination follow-up.
Coverage excludes other modalities. Failures retain the previous snapshot
and back off for 1, 2 then 4 days. Rejected refresh exits 2. A deferred run
spends no request. Inspect stale and checked even on a successful command.
ETag and Last-Modified are reused when available. A 304 still costs one GET.
A normalized SHA-256 digest detects identical observations without validators.
The digest is not a signature.

[Candidate units](https://openrouter.ai/docs/guides/overview/models) are USD
per token or request, unlike the reviewed per-million rates. Context length
is in tokens. Candidate strings preserve up to 32 fractional digits.
Missing prices and dynamic router sentinel -1 become null. Explicit zero
in one dimension never grants free access. Check added, changed and missing
IDs against the provider's official terms before proposing a reviewed update.
A disappearance is not proof of retirement. Do not republish raw catalogs.
No remote URL, auth binding, price file or code can be supplied via the CLI.

[OpenAI model listing](https://developers.openai.com/api/reference/resources/models/methods/list)
requires authorization. [DeepSeek models](https://api-docs.deepseek.com/api/list-models/)
and [Gemini model metadata](https://ai.google.dev/api/models) do not replace
[Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) or other official
price sheets. Existing per-tenant, credential and region model caches remain
separate. No account model scans, community price overrides or private feeds.

## Next steps and rollback

[New API's reservation lifecycle](https://docs.newapi.pro/zh/docs/guide/console/settings/rate-settings)
informs the roadmap. The [virtual budget](BUDGETS.md) is independent of shadow events.
See the [test-only transaction model](SYNTHETIC_BUDGETS.md) for synthetic
credits, then test invoice reconciliation. Additional enforcement requires explicit
approval. Payments and resale are separate decisions. To roll back, stop the
maintenance job and shadow writers and reinstall v1.8.0. Its existing tables
are unchanged. Preserve the database for audit.

## Candidate review

Run `ai-core pricing catalog` offline or import `catalog` from
`aicore.price_candidates`. [Revisioned source](../aicore/price_candidates.json)
lists selected observations in USD per million text tokens. Null means
unknown, including effective dates. No inference about account access,
discounts, existing balances, ancillary costs or actual bills is possible.
Only `pricing list` supplies the rates used for quotes.

- Direct sources are manually checked against [OpenAI Standard](https://developers.openai.com/api/docs/pricing),
  [DeepSeek peak](https://api-docs.deepseek.com/quick_start/pricing)
  and [Gemini paid Standard](https://ai.google.dev/gemini-api/docs/pricing).
  See each row's scope. The daily job reports review dates without
  contacting these providers or assuming credentials. Recheck at 30 UTC days.
- [OpenRouter](https://openrouter.ai/docs/api_reference/models) prompt
  and completion amounts are per token. Multiply by one million using
  decimal arithmetic. A dynamic -1 stays unknown. These observations
  apply only to that router, even for a matching underlying model.
  Bundled router observations go stale the next UTC date. Future dates
  always count as stale. A fresh workflow report never resets bundled dates.

### Daily operations

[Daily price review](../.github/workflows/price-review.yml) runs on main
at 06:17 UTC, subject to GitHub scheduling. Inspect the run at its exact
commit and download its 14-day `price-review-<sha>-<run_id>` artifact.
Treat IDs in review.json as untrusted text. The artifact is unsigned.
No write token, PR trigger, user keys or application database is needed.

To run independently from the checkout, use a new dedicated directory
outside the repo and reuse its state on subsequent runs. This is an
explicit public network operation.

```sh
python -m ci.price_review ../review-state/metadata.sqlite3 ../review-state/review.json
```

Read `openrouter.requests` as reserved GET attempts, including conditional
304s and failures. One scheduled slot daily, at most one public text-page
GET per attempt and per 24 hours with shared state. Concurrent jobs queue.
Reruns skip fetching. A delayed previous run can defer the next one.
The Actions cache stores only disposable review state including validators,
model IDs, rate fingerprints and selected amounts. Cache eviction or
interrupted saves can lose the baseline and reset the cooldown. Separate
local runs and explicit CLI refreshes use independent budgets.

Check status, checked (last accepted epoch seconds), stale, digest,
count and unknown (missing prompt or completion). A rejected page fails
the job with 1/2/4 day backoff and preserves the previous snapshot.
A next link, missing total or 1000 rows also requires manual investigation.
Without two accepted pages changes stays null. Otherwise added, missing
and changed report counts and up to 20 IDs each. Changed covers the
tracked token and request rates, excluding context length. Missing means
absent from this page only. Compare samples with the repository even
on the first successful run.

Review evidence before opening an ordinary PR. Update exact IDs, scopes,
checked dates and amounts only where verified, increment revision and run
`python -m unittest discover -s tests -p 'test_pric*.py'`. Roll back with
a corrective revision or revert the workflow. No automation updates the
repository, signed catalog, PriceBook or billing ledger.
