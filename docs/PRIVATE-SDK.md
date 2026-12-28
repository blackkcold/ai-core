# Keep a familiar chat SDK and a single local budget

This host example works with the v1.17.0 wheel. An application that already
uses typed OpenAI or Ollama Python replies can keep its response handling
without opening a gateway. The [existing HTTP SDK path](INTEROP.md) has
different policy. Profile v1 has a separate attempt counter. Neither supplies
the private capsule's project journal to an SDK call.

## From an empty directory

Use a clean Python 3.11+ virtual environment, [install AI Core](DISTRIBUTIONS.md)
and copy the reviewed [private_sdk.py](../examples/private_sdk.py) beside
your application. Install only the SDK used by that application. The tested
versions are openai==2.15.0 or ollama==0.6.1 with httpx==0.29.0.
These are optional host dependencies. Disable request logging and avoid
ambient credentials and proxies. Ollama Python initializes a default client
on import. A SOCKS proxy without its optional dependency caused an import
failure in the lab even before constructing the bound client.

From a private working directory, use an exact local model tag. Inspect the
file offline before configuring a fresh project. On Windows PowerShell 5.1
use [UTF-8 output](BUNDLES.md). Keep AI_CORE_STATE_DB fixed to a private
absolute path in production.

```sh
ai-core capsule bundle-example --model llama3.2:latest > app.json
ai-core capsule doctor app.json
ai-core budget configure --project reader --model llama3.2:latest --ceiling 500 --max-output 64
```

The next example contacts local Ollama when invoked. Do not expose this
binding to remote callers. The operator controls the recipe, project, stable
intent ID and choice of adapter. Replace completions with native for Ollama
and use reply.message.content instead of reply.choices[0].message.content.
Never route an uncertain call to the other adapter.

```python
import os
from contextlib import closing
from aicore import capsule, Settings
from aicore.budget import ProjectBudget
from aicore.store import Store
from private_sdk import completions, doctor, sdk_chat

recipe = capsule.load_bundle("app.json")["chat.private"]
print(doctor(recipe)["version"])
with closing(Store(os.getenv("AI_CORE_STATE_DB", Settings().state_db))) as db:
    reply, receipt = sdk_chat(completions, recipe, "hello",
                              budget=ProjectBudget(db, "reader"), intent="local-1")
    if receipt["status"] == "completed":
        answer = reply.choices[0].message.content
    else:
        print(receipt["status"])
```

## Boundary of private-sdk-preview-1

The optional SDK serializes and parses real requests and responses. A
synchronous HTTPX transport consumes only the exact method and path in
process. Port 1 is a placeholder, never opened. No headers are forwarded.
Only Core can contact the fixed Ollama loopback endpoint. The host can also
call completions or native directly with a decoded dictionary and the same
budget and intent arguments. Bind functions statically. Do not load code
from files named by a recipe or catalog.

| Input | Accepted subset | Output |
| --- | --- | --- |
| Chat Completions | Exact model and max_completion_tokens, one user text, stream absent or false | One assistant choice with stop or length and measured usage |
| Ollama Chat | Exact model and options.num_predict, one user text, stream false, tools absent or empty | Final assistant message, done_reason and both token counts |

Unknown fields, sampling controls, tools, arrays and extra messages are
rejected before admission. Doctor checks the recipe only. The SDK version,
budget, installed tag and actual model behavior remain unchecked offline.
IDs and timestamps in projected replies are local. The original Core receipt
remains separate. Reported token counts do not establish price or entitlement.

A partial reply is labeled length. Other non-successes return no reply.
An internal 409 conveys that state to the SDK without fabricating usage.
OpenAI retries are disabled. Missing final usage or lost transport after
dispatch retains the hold. Inspect budget status by intent before recovery.
Cancellation via a host Event is cooperative. Late valid usage can settle even
when output is suppressed. Timeout starts at Core invocation, excluding SDK
setup. Unexpected SDK or serialization exceptions can leave execution
uncertain. Inspect the journal and never log request bodies or raw exceptions.

## Repeat the checks

From a checkout with an installed wheel, run
`python -I tests/test_private_sdk.py -v` for both dictionary adapters and
`python -I tests/test_private_sdk.py --sdk -v` with both optional SDKs for
typed replies. The tests intercept urllib below Core. Each accepted chat
uses one synthetic inventory GET and one synthetic POST. Pre-cancel,
mismatched binding, exhausted budget and duplicate add none. No live model,
new developer adoption or remote compatibility is measured.

See the [OpenAI retry documentation](https://github.com/openai/openai-python/tree/v2.15.0#retries),
[Ollama client options](https://github.com/ollama/ollama-python/tree/v0.6.1#custom-client),
[HTTPX custom transports](https://www.python-httpx.org/advanced/transports/)
and [prior incident evidence](ADR-CAPSULE.md). To remove the example, stop
using the adapter and retain the original bundle, DB and intent IDs. The
original capsule entry point can inspect and reuse the same state.

## Metadata acceptance at the v1.17 baseline

SignedCatalog currently accepts only advisory features on known nonlocal
providers. A host pins URL, key and channel. Read revalidates the stored
envelope, and a bounded explicit refresh preserves the last verified revision
on failure. Schema v1 has no signed expiry. Each refresh can send one GET.
The provider inventory's separate fresh and stale caches and the daily
price review do not prove freshness of this signed snapshot.

Before enabling unattended refresh, test a separate version with signed issue
and expiry times using a fake clock. Mark legacy freshness unknown. Require
zero requests for reads, at most one conditional GET per source and window
across concurrent hosts, bounded failure backoff and no renewed signature
lifetime on 304. Test rollback, equal-revision conflicts, bad signatures,
offline expiry and restart with last-good display data. Never let metadata
supply endpoints, credentials, prices, budgets or execution permissions.
[The v1.18 host API](INTEGRATION.md#optional-online-model-metadata-separate-from-routing)
now shares refresh slots and reports local observation age. Signed expiry
remains a future schema decision. No production key or background updater is added.
