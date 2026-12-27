# AI Core v1.5.0 — Search Core and incremental retrieval

## Included

- Python applications can call `Core.search` and `Core.search_events` in process. The embedded runtime shares the gateway's provider routing, cooldowns and SQLite budget accounting.
- The authenticated `POST /v1/tools/web_search/events` endpoint streams source outcomes and a final result or error. Python, TypeScript, Swift and Kotlin clients support this endpoint.
- Search hits include `sources` and `evidence_id`. Duplicate URLs retain source ranks. The fingerprint identifies the selected record. Applications remain responsible for verifying claims.
- Linux checks cover offline contracts, security and runtime behavior. SDK checks follow changed dependencies. Releases require the full matrix.

## Compatibility and verification

Existing JSON search, MCP, CLI and SwiftPM clients remain supported. Upgrade the gateway before using the new event endpoint. Allow the two additional hit fields in strict decoders. The first lookup after upgrade uses a fresh cache namespace. Stream cancellation is cooperative. In-flight calls count toward quota, and simultaneous uncached streams reserve independently.

The 19 search profiles and opt-in billing defaults are unchanged. The legacy HTTP and MCP stdio regression passed on the baseline and candidate with a mock upstream. The [macOS consumer comparison](https://github.com/blackkcold/ai-core/actions/runs/52045764009/job/160924850764) passed the same ten NewsBar adapter tests with AI Core 1.3.0 and the candidate. No paid provider calls or production deployments were used. Windows and Android devices were not tested.

## Installation and license

Install from source with Python 3.11 or later and Git using `python -m pip install git+https://github.com/blackkcold/ai-core.git@v1.5.0`. For an offline demonstration in the source checkout, run `python -m examples.embedded_search`. See the [migration guide](https://github.com/blackkcold/ai-core/blob/v1.5.0/docs/SEARCH_CORE.md).

Original project material is now distributed under [MITNC-1.0](https://github.com/blackkcold/ai-core/blob/v1.5.0/LICENSE), a source-available license. Earlier releases retain their original licenses. Third-party and independently licensed material retains its own terms.
