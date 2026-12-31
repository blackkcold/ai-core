# Search Core review and migration

## Scope and dependency map

The baseline is v1.4.0 (b7a3ab6) plus the MITNC-1.0 migration (b3333a9).
The embedded Python runtime previously exposed chat, streaming chat and model
discovery. HTTP, MCP and CLI already shared SearchRouter. The independent
SwiftPM package implements host policy, tool continuation, reading, model
dispatch and answer verification through injected ports. The Python H1/H2
test consumer replays fictional cases. It has no production dispatch role.

The new portable boundary is **retrieval**. It returns attributed records,
without autonomously opening links, running tools or generating an answer.
This preserves host control over which content may reach a model.

| Component | Responsibility |
| --- | --- |
| `aicore.search` | Parse and trim query, validate options, select enabled sources, enforce quotas and cooldowns, control dispatch, cache and report outcomes |
| `search_providers`, `search_free`, `search_extra` | Existing 19 reviewed search profiles, protocol calls, URL and text normalization, provider ranks and recency handling |
| `search_evidence` | Stable first-seen ordering, canonical URL grouping, source list and reproducible evidence IDs |
| `Store`, `Transport`, `Settings` | Shared transactional SQLite ledger, bounded network reads and operator configuration |
| `Core`, `Service`, CLI and MCP | Bind lifecycle, caller identity and transport to the same SearchRouter implementation |
| `openapi.search_request_schema` | Shared OpenAPI and MCP discovery schema. SearchQuery enforces runtime constraints |
| REST clients | Submit requests and consume JSON or SSE. Each native client reuses its chat frame reader |

The model registry in providers.json is separate. Search routing never
consults the model catalog. No new vendor, dependency or live model is required.

## Start and migrate

Run `python -m examples.embedded_search` from the repository root for an
offline demonstration. It injects a Wikipedia-shaped fixture. For a real
keyless request from a trusted Python 3.11+ host on Linux, macOS or Windows,
install the package and run the following only if sending the query to
Wikipedia is appropriate.

```python
from aicore import Core, Settings

with Core(Settings()) as core:
    result = core.search({"query": "Astronomy", "provider": "wikipedia"})
    for hit in result["hits"]:
        print(hit["title"], hit["url"])
```

Reuse one runtime per host with a durable writable state path.
`Settings()` uses safe defaults. Use `Settings.from_env()` for operator
overrides. A supplied Store remains caller-owned. Tenant names partition
usage and cache, while upstream quotas remain shared. Embedded callers are
trusted. Deploy the authenticated gateway for untrusted callers, use TLS
off loopback and keep vendor secrets there.

1. Upgrade the gateway first. Keep existing `POST /v1/tools/web_search`,
   MCP `web_search`, CLI and SDK search methods. Older clients can ignore the
   new hit fields. Strict decoders should allow `sources` and `evidence_id`.
   There is no database migration. The versioned cache key causes a cold
   first lookup. Old rows expire under the existing TTL.
2. Adopt streaming per client when the gateway advertises
   `POST /v1/tools/web_search/events`. Send the normal SearchRequest.
   Use Python `AICoreClient.search_events(request)`, TypeScript
   `streamSearch(query, options, signal)`, Kotlin `streamSearch(JSONObject, callback)`
   on a worker thread, or Swift `streamSearch(_:onEvent:)` with URLSession.
   A device's loopback address points to that device. Use a reachable TLS
   gateway for Android. Windows can also consume the HTTP API directly.
   Keep JSON search on older servers. Never retry a partially consumed
   stream automatically because a dispatch may already have spent quota.
3. Existing AICoreSearch hosts may continue standalone. To reuse the gateway,
   adapt the host's retrieval port only, redeem its permit before I/O, use
   one explicit source and `max_attempts=1` per authorized search, and pass
   records through existing host evidence and verification policy. Never
   translate a gateway result directly into a verified answer. Keep the
   H1/H2 fixtures and their pinned consumer hashes unchanged.
4. Roll back by disabling the new client method first, then pinning the prior
   gateway. Publish a new package version only through the normal release
   process. No SwiftPM or downstream release is required for a server update.

## Retrieval v1 contract

[Portable example](../contracts/retrieval/v1/example.json) and the generated
OpenAPI SearchRequest, SearchResponse and SearchEvent define this interface.
The version here is independent of the package version and the offline
[H1](../contracts/search/v1) and [H2](../contracts/search/v2) contracts.

The request accepts a trimmed 1–600 character query, limit 1–20,
max_attempts 1–6 (default 3), mode, language, category, recency and an
optional explicit provider. Automatic routing respects categories.
Explicit providers must be enabled. Free-first stops at the first nonempty
source. Deep tries eligible sources sequentially within the same attempt
budget. The semaphore caps concurrent calls across requests per router.
The first 20 normalized candidates per source enter date filtering.
Unknown dates carry no freshness guarantee. Provider order then upstream
rank determine priority. Canonicalization drops tracking parameters,
fragments, leading www and trailing slashes and sorts query parameters.
These heuristics can group distinct URLs. Inspect the original sources.

A hit keeps its winning fields. `sources` records provider, rank and URL
for each retained match, including later duplicates. Recompute
`aicore.search_evidence.evidence_id(hit)` over the compact UTF-8 JSON array
`[provider,rank,url,title,snippet,published_at,inline_content]` using literal
Unicode and lowercase SHA-256 hex. This fingerprints the selected record.
It does not authenticate the publisher, verify claims or cover the source
list. Treat content and URLs as untrusted. Only the separate pinned-DNS
web_fetch path should retrieve a page.

A stream starts after request validation. It contains contiguous zero-based
`seq` values, `version=1`, `started`, zero or more `provider` outcomes and
one terminal `result` or `error` with a safe code. Cached results omit provider
events. Skips appear in result failures. No eligible source yields
`provider_unavailable`. Exhausted attempts can return empty hits with failure
provenance. HTTP uses UTF-8 SSE data frames and ends with `[DONE]`, following
[WHATWG framing](https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation).
Require a terminal event before accepting a stream. A broken connection
without one is incomplete.

`Core.search_events(request, cancel=threading.Event())` accepts a caller-owned
flag. Set it to request cancellation or close the iterator between events.
The stream uses the operator timeout as a whole-run budget measured by
[time.monotonic](https://docs.python.org/3/library/time.html#time.monotonic).
Waiting for slots and consuming events take time too. The remaining time
bounds each socket timeout. Cancellation is cooperative. Blocking I/O may
return late and disconnect detection occurs on writes. Late provider
results are discarded and reservations stay counted. Synchronous search
retains per-call timeouts and identical-request coalescing. Streams share
completed cache entries but run independently on simultaneous misses so
one caller cannot cancel another. Budget for those independent attempts.

## CI and review checklist

- Linux always compiles and runs the full Python 3.11–3.13 offline suite,
  including security, release, retrieval, Swift fixture and routing contracts.
  Docker build, Compose profiles and loopback health run for package/runtime
  or container changes. Docs and license only use Linux checks.
- SDK paths select their platform. Package.swift selects macOS. Shared
  contracts, gateway schemas, CI changes and unknown build inputs select
  all. Swift retains client typecheck, SwiftPM tests and release build.
  Manual dispatch, weekly schedule and release pushes use the full matrix.
  No GPU runner is requested.
- The classifier uses the PR merge base or push before/after range, full
  history, NUL-delimited paths and both sides of renames. Missing history
  falls back to full checks. The always-running gate checks explicit job
  results against selection. Release directly requires the entire matrix
  plus the gate and the exact main release subject. See
  [GitHub job dependencies](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idneeds).
  Repository branch protection remains an operator setting.
- Reproduce with `python -m unittest discover -s tests` and the TypeScript
  compilation and replay commands in [CI](../.github/workflows/ci.yml).
  Tests exercise synthetic transports, loopback authentication, cache isolation,
  cancellation, timeout, source ordering, deduplication, malformed responses,
  quota gates and split UTF-8 frames. Confirm remote jobs on the PR before
  release. Separate device, downstream and live provider evaluation requires
  the corresponding environments and consent. Offline fixtures cannot measure
  retrieval quality, account entitlement or answer accuracy.

## Compatibility evidence by layer

| Check | What it actually exercises |
| --- | --- |
| `tests/test_search_contract.py` | C0 H1/H2 hashes, fictional cases and rejection rules in Python |
| `tests/test_search_core.py` and `tests/test_service.py` | Runtime retrieval, SSE, terminal states and cache behavior on synthetic transports |
| `tests/test_search_legacy.py` | The original HTTP POST and MCP stdio JSON-RPC loop with a mocked Firecrawl upstream, no event fixtures |
| `swift test` in AI Core | SwiftPM package tests on macOS |
| `ReaderSearchHarnessAdapterTests` in news-bar | The downstream Swift adapter compiled against a specific dependency resolution |

For a baseline comparison, export AI Core b3333a95 into a fresh temporary
directory, copy only `tests/test_search_legacy.py` into its tests folder,
and run `python -m unittest discover -s tests -p test_search_legacy.py -v`
from both roots. The assertions allow additive hit fields and verify legacy
rank, title, URL, snippet, inline content, date caveat, warning, cache,
attempt count, and MCP text/structured response parity. Separate HTTP
and MCP tenants must each dispatch exactly once on two identical calls.

The downstream baseline at news-bar 5bf7a2b4 pins AI Core **1.3.0**
(ecbd76c5). On macOS, use two disposable exports of that consumer commit.
Unset both NEWSBAR_AI_CORE_LEGACY and NEWSBAR_AI_CORE_PATH for the baseline.
For the second export only, set NEWSBAR_AI_CORE_PATH to the absolute
candidate package root. Run `swift test --filter ReaderSearchHarnessAdapterTests`
with a distinct `--scratch-path` for each build. Check that both runs execute
a nonzero number of tests. Keep consumer source and committed resolution
unchanged. This checks Swift compatibility independently of the HTTP API.

## Swift host example for a run-wide body limit

[DisclosurePortTests](../clients/swift/SearchHarnessTests/DisclosurePortTests.swift)
uses only public Swift interfaces. Run `swift test --filter DisclosurePortTests`.
The example lives in the test target. Existing hosts retain their own policy.

1. Let the retrieval port read within `maxReadDispatches` and `maxSuccessfulPages`.
   Admit only authorized spans in the policy and tool ports. Character limits
   alone can admit short excerpts from many sources.
2. Share one host guard per run across turns and any adapters that can send
   evidence. Count the union of visible span source indices, preserving each
   index and ID binding. A reserved source without a visible span costs no body
   slot. Runner and Ledger already enforce stable cumulative views. The example
   also rejects rebinding across independently constructed turns.
3. Check the exact outbound projection. Tool output and text can carry data
   outside the evidence map. This example rejects both and assumes trusted,
   body-free metadata, including query, lead title, IDs and repair instructions.
   Hosts needing richer results must authorize them separately. The guard
   assumes trustworthy source attribution and cannot detect mislabeled text.
4. Serialize consent changes and dispatch, check cancellation and redeem the
   run's model permit immediately before handoff. Keep the reservation if
   dispatch may have occurred. Revocation cannot recall in-flight bytes.

The example covers a nonstreaming port in one process. Apply the same check
before starting a streaming transport. A separate retry run needs an explicit
host decision about consent and prior disclosures.
