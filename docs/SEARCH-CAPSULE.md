# Public Wikipedia search without a chat model

A trusted host can use `search.wikipedia` (preview-1) from an installed
wheel. No AI Core daemon, model, account or runtime dependency is required.
Only send a query the user has chosen to share publicly. The English
Wikipedia Action API receives the text in a GET URL and sees network
metadata. Never pass private prompts, conversation history or secrets.

## Configure once

In a private working directory use a stable absolute AI_CORE_STATE_DB path
for production. The CLI defaults to .ai-core-state.sqlite3 in the current
directory. These two commands are offline and create no database.

```sh
ai-core capsule search-example --limit 5 > wiki.json
ai-core capsule doctor wiki.json
```

Windows PowerShell 5.1 users can generate the same UTF-8 file with
`ai-core capsule search-example --limit 5 | Set-Content -Encoding utf8 wiki.json`.
The plan checks the recipe and registered keyless endpoint. Availability
and remaining quota are unknown. A recipe declares only the preview version,
capability, public-query privacy, source, language, request unit and 1–20
result limit. It cannot authorize requests or supply a URL, session or key.

## Run only with permission

**The following examples can send a real public query.** The host must
explicitly choose the search operation, allow Wikipedia, bind durable state
and supply a daily ceiling. Chat invoke rejects this recipe. Search rejects
a chat recipe. Neither path chains to the other. Use separate opaque IDs for
independent intents. Choose one example per intent.

```sh
echo "Lunar eclipse" | ai-core capsule search wiki.json --project reader --request-id public-1 --allow-wikipedia --daily-limit 10 --query-stdin
```

For Python, bind host policy once. Keep the store open while serving requests.

```python
from contextlib import closing
from functools import partial
from aicore import capsule
from aicore.settings import Settings
from aicore.store import Store

cfg = Settings.from_env()
recipe = capsule.load("wiki.json")  # or capsule.search_example(limit=5)
with closing(Store(cfg.state_db)) as db:
    lookup = partial(capsule.search, recipe, store=db, settings=cfg,
                     project="reader", allow_wikipedia=True, daily_limit=10)
    result = lookup("Lunar eclipse", request_id="public-2")
    if result["receipt"]["status"] == "completed":
        hits = result["output"]["hits"]
```

For Node copy the [helper](../examples/capsule-node.mjs) into a trusted host
and bind the absolute installed CLI and local recipe paths. The named
searchWikipedia call grants permission for that source. The optional sixth
Linux private directory argument selects its state.db and a minimal child
environment. The [desktop experiment](DESKTOP.md) freezes a chat-only
launcher from v1.14.1 and does not provide search.

```js
import {searchWikipedia} from './capsule-node.mjs';
const lookup = (query, id) => searchWikipedia(cli, recipePath, 'reader', id, query, 10);
const {receipt, output} = await lookup('Lunar eclipse', 'public-3');
```

## How to read the receipt

- SearchRouter consumes one existing provider reservation per attempted
  dispatch, including failures and interruptions. It permits at most one
  direct GET to https://en.wikipedia.org/w/api.php with no proxy, credentials,
  redirects, pagination, article fetch, model fallback or automatic retries.
  `attempts` counts reservations and `requests` counts local GET attempts.
  Neither proves remote receipt. A commit interruption can leave unknown
  reservation status. The price stays null. ProjectBudget tokens are unrelated.
- Project scopes attempts and cache. Limits and cooldowns are shared across
  projects in the same database. The effective UTC daily ceiling is the
  smaller of the host's 1–60 choice and the existing Wikipedia daily limit.
  Keep the policy consistent across workers and ordinary search callers.
  Existing source disablement and configured monthly limits apply. Monthly
  tracking begins when configured. There is no retroactive accounting,
  universal per-user cap or guarantee across databases.
- A reserved project/request ID cannot dispatch again, even after a crash.
  A cache hit precedes admission and consumes no ID or quota. IDs identify
  dispatch attempts, never a stored answer. Do not switch IDs to retry an
  uncertain operation. After dispatch cancellation is cooperative. A
  threading.Event passed as cancel can suppress a late result but cannot
  revoke an upstream request. Transport deadlines do not kill processes.
- CLI exit 0 includes a valid empty result. Exit 2 can carry a failure
  receipt or indicate rejected configuration with no JSON. Check status
  before using output. Successful hits retain Search Core rank, URL, title,
  snippet, duplicate sources and evidence_id. Match the ordered list against
  receipt.evidence_ids. IDs identify the displayed evidence. Independently
  verify claims. Treat all returned text and links as untrusted data.
- No result cache by default. Opt in using cache_seconds or --cache-seconds
  (0–86400, bounded by the existing search TTL). Cached hits can reveal what
  was searched even without a raw query field. Keys isolate project, query,
  scope and effective TTL. Protect the database and avoid logging output.
  The receipt omits query and snippets. Keep identifiers free of personal data.

## Verification and source terms

[Installed CLI and Python fixtures](../ci/search_capsule_smoke.py) intercept
transport before any real HTTP. To include Node on Linux, run from a checkout
with an installed test venv at env and Node on PATH.

```sh
env/bin/python -I ci/search_capsule_smoke.py "$PWD/env/bin/ai-core" "$PWD/examples/capsule-node.mjs"
```

[Offline tests](../tests/test_search_capsule.py) exercise concurrency,
timeouts, invalid attribution and isolation. No live source availability,
accuracy or vendor quota was tested. Existing HTTP, MCP, ordinary search,
chat and Profile v1 keep their interfaces. No remote capsule endpoint.

Review [API:Search](https://www.mediawiki.org/wiki/API:Search),
[API etiquette](https://www.mediawiki.org/wiki/API:Etiquette),
[Wikimedia API usage guidelines](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_API_Usage_Guidelines)
and [terms of use](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use).
The adapter uses the existing versioned AI Core User-Agent and project URL.
Respect identity, rate and attribution requirements, link to source pages,
and check applicable licenses before reusing content. Local limits convey
no entitlement to service.
