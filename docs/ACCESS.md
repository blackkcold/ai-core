# Offline access evidence and onboarding

Start with one command. It does not open a database, call a provider, fetch
a remote catalog, probe localhost or print credential values.

```sh
ai-core free-models --offline
ai-core free-models --provider openrouter --doctor
ai-core free-models --provider gemini
ai-core free-models --provider cloudflare-workers-ai
```

The embedded equivalent is `from aicore.access import access_catalog`, then
`access_catalog("openrouter", doctor=True)`. Provider filtering and doctor
both imply offline mode. A successful report exits 0 even with warnings.
Unknown or unreviewed provider IDs exit 2. A missing record means no review.
The default `ai-core free-models` still probes local runtimes. The gateway's
existing discovery shape is unchanged. The deprecated Gemini example has
been removed from the cloud suggestions.

## Read the report

The versioned access_evidence section of [providers.json](../aicore/providers.json)
annotates selected services. Each record identifies provider, capability and
optional model, eligibility, data policy, official sources and a UTC review
date. Schema v1 validates the exact fields, unique identities, dates, enum
values, quota shape and HTTPS links. A null amount means no fixed allowance
claimed. A null model describes a service or runtime. All records are display
only. Doctor warns on missing credentials, unavailable adapters, deprecated
entries, dates in the future and evidence at least 60 days old. The age
threshold is a project review policy. A current review never verifies an
account, contract, quota balance, network availability or residency.

| Access class | Interpretation and Core behavior |
| --- | --- |
| local | Ollama or LM Studio with installed weights. Check hardware, licenses and the actual server. No hosted allowance is implied. |
| zero_price_route | Only openrouter/free uses the keyed free cloud counter. Account limits vary. Published limits for IDs ending in :free do not establish this router's ceiling. |
| conditional_tier | Eligible Gemini projects may have unpaid quota. The API adapter still requires the metered chat limit. Cloudflare is research only. |
| public | Wikipedia reads have identity-dependent limits. The displayed User-Agent example is conditional. Core's own daily cap still applies. |
| metered | The selected OpenAI image model requires an independent image allowance and explicit approval. |
| trial | Reserved for verified time- or credit-limited offers. No trial is currently claimed. |
| unknown | Never infer zero cost. Google documents [automatic reassignment of the deprecated Gemini alias](https://ai.google.dev/gemini-api/docs/deprecations). |

`core_gate` reports the installed adapter policy. `credential_env` comes from
that adapter. Neither field is accepted from evidence records. A trial,
expired record or pricing change cannot enable a route. The existing
[optional signed display catalog](../aicore/catalog_snapshot.py) stays separate.
No new publisher, production key, automatic refresh or live signed feed is
configured. To update evidence, review every source, change only the affected
records and their verified_at dates, then run the checks below.

OpenRouter distinguishes [client functions from server tools](https://openrouter.ai/docs/guides/features/server-tools).
Server tools can run remotely and [additional charges can apply](https://openrouter.ai/docs/api/reference/limits).
Core accepts standard client function definitions only for OpenRouter, including
automatic selection and streaming. Keep provider-side settings and externally
configured plugins under operator control. Local counters are not spending caps.

## Configure a known route

Save the following UTF-8 JSON as profile.json. Keep credentials in a trusted
environment. The disabled example can be checked without an account.

```json
{
  "version": 1, "id": "review-demo", "provider": "openrouter",
  "region": "global", "model": "openrouter/free",
  "enabled": false, "free_only": true, "daily_limit": 1
}
```

```sh
ai-core profile validate profile.json
ai-core profile doctor profile.json
```

The second command reports disabled and exits 2. It can initialize local state.
Use [profile instructions](PROFILES.md) to enable a reviewed configuration.
An enabled hosted profile sends prompts to the selected provider. For
local-only operation, select an installed local model explicitly.

## Repeatable onboarding cases

In a checkout, run `python -m unittest discover -s tests -v`. For installed
cases also run `python ci/distributions.py build dist` in a clean checkout
with build tools installed, an unused output directory and loopback port
1234 available. CI exercises installed packages on Linux and Windows.

| Scenario | Reproducible evidence | Self-service boundary |
| --- | --- | --- |
| Local configuration and one CLI turn | ci/profile_smoke.py creates a file via the native shell, checks disabled and enabled states, calls a loopback fixture and blocks a second turn | A trusted local replacement can use the fixed compatible slot without Core edits. |
| Existing hosted credential reference | tests/test_access.py and tests/test_profiles.py check environment names, missing keys, synthetic responses and shared limits | Configuration only for supported adapters. New hosts require review. |
| Installed SDK and Search | ci/installed_smoke.py verifies embedded search events and cache. tests/test_search_legacy.py exercises HTTP and MCP with synthetic upstream data. | Existing providers only. New search protocols need adapters. |
| Image tool bridge | tests/test_images.py checks inert proposals, explicit approval and independent limits. ci/image_smoke.py checks the installed CLI and second-attempt denial. | Existing paid adapter only. No vendor inference is tested. |
| Display-only research | tests/test_access.py rejects Cloudflare registration and image dispatch. tests/test_catalog_snapshot.py rejects signed policy fields with the optional verifier installed. | Evidence cannot install a provider or grant permissions. |

These are selected regression cases. The 90% self-service target requires a
representative set of actual integration requests, a defined observation
period and recorded outcomes, including failures.

### Image research

Cloudflare documents [FLUX.1 Schnell](https://developers.cloudflare.com/workers-ai/models/flux-1-schnell/)
and a [shared allocation](https://developers.cloudflare.com/workers-ai/platform/pricing/)
of 10,000 Neurons per day resetting at 00:00 UTC. This is not a fixed image
count. Paid plans may incur overage. Before any adapter, review the account
binding, model license, [data terms](https://developers.cloudflare.com/workers-ai/platform/data-usage/)
and a provider-enforced no-overage policy. No Cloudflare endpoint or key
binding was added. The [current image path](IMAGES.md) remains opt-in.
