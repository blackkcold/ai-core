# AI Core v1.3.0 — SearchHarness follow-up budget and resilient tool continuation

This patch-level release improves the embeddable `AICoreSearch` SwiftPM harness used by lightweight research hosts. Existing provider, quota and HTTP/MCP API defaults are unchanged.

## Included

- **One bounded follow-up page budget**: `SearchBudgets.maxSuccessfulPages` now accepts up to 4 (default remains 3), and the H1/H2 request schemas and pinned contract fixtures are synchronized. A host that spent three successful pages in its initial retrieval can keep one additional page for a model-requested follow-up without lifting the other hard ceilings.
- **Tool failures no longer discard answerable evidence**: in `jsonBatch` tool mode, a failed tool execution or a batch that produces no new visible spans continues to the bounded second model turn with the tool results while keeping the base evidence visible. The model can still answer from the original evidence; protocol violations, deadline cutoffs, native continuation checks and one-permit runs retain their strict terminal behavior.
- **Verification**: 55 offline Swift `AICoreSearchTests` passed locally, including the new budget and failed-tool continuation regressions; Python search-contract tests passed with the updated pinned fixture hashes. No live provider or model calls were made.

## Compatibility and boundaries

`AICoreSearch` remains an embeddable library module with host-injected retrieval, model transport, policy and verification ports; it has no standalone HTTP API or service. The harness contracts still reject unknown capabilities and unbounded requests, and these fixtures verify deterministic contract behavior only — not live provider quota, model quality or UI integration.

MIT licensed. See the repository documentation for deployment and operation.
