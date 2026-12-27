# One local file for three independent capabilities

In a new private directory with [AI Core installed](DISTRIBUTIONS.md), generate
one file and inspect it. Both commands are offline and need no account, model
or database. Replace the example tag with a local Ollama tag, or omit
`--model llama3.2:latest` to declare only search and image.

```sh
ai-core capsule bundle-example --model llama3.2:latest > app.json
ai-core capsule doctor app.json
```

For Windows PowerShell 5.1 write UTF-8 with
`ai-core capsule bundle-example --model llama3.2:latest | Set-Content -Encoding utf8 app.json`.

The keys under `capabilities` in the report are the host's menu. Inspect
`requires`, `candidate` and `unit` for each. Availability is unknown. The
report is not an input file. No action is selected by default.

## Swap a recipe

The local UTF-8 file has two fields, `"version": "bundle-preview-1"` and
`"recipes"`, a nonempty array of the existing preview-1 recipe objects.
Keep at most one of each. Remove unused entries or change the Wikipedia
`limit` to 3, then run doctor again. A single original recipe works too.
The entire file must validate within 16 KiB. Unknown fields, duplicate keys,
nested bundles and includes fail closed. Keep Profile v1 operator credentials
and policy separate. A budget field here names a unit only.

Use a host-owned local path and update it atomically. Python loads a snapshot.
Reload on a trusted configuration change. CLI processes revalidate the file
on every call. If approval depends on an inspected revision, keep its private
copy fixed through execution. Never let remote input choose the file,
operation, project, state path, approvals or limits.

## Python host

```python
from aicore import capsule

recipes = capsule.load_bundle("app.json")
for name, recipe in recipes.items():
    print(name, capsule.plan(recipe)["requires"])
```

The host opens one durable Store. The following functions receive that store
and separate host decisions. Only call search for text explicitly approved
for public disclosure. Chat requires an operator-configured local project.
A proposal by itself never generates an image.

```python
from aicore.budget import ProjectBudget

def private_chat(store, text, intent):
    return capsule.invoke(recipes["chat.private"], text,
                          budget=ProjectBudget(store, "reader"), request_id=intent)

def approved_public_search(store, public_query, intent):
    return capsule.search(recipes["search.wikipedia"], public_query, store=store,
                          project="reader", request_id=intent,
                          allow_wikipedia=True, daily_limit=3)

def propose(completion):
    reply = completion.model_dump(exclude_none=True)
    return capsule.image_proposal(recipes["image.generate"], reply)
```

Use [image review](IMAGE-CAPSULE.md) for any subsequent metered dispatch.
Pass the same selected image recipe and reviewed request. Require independent
approval, a credential and a separate daily attempt limit. Never pass a chat
transcript to search or image. Check membership before offering an action.

## CLI and Node

Set AI_CORE_STATE_DB to one stable absolute private file. With the example
tag installed, the operator can configure a new chat project once and run a
local prompt. This can contact local Ollama.

```sh
ai-core budget configure --project reader --model llama3.2:latest --ceiling 500 --max-output 64
echo hello | ai-core capsule invoke app.json --project reader --request-id chat-1 --prompt-stdin
```

For [public search](SEARCH-CAPSULE.md) or [reviewed image](IMAGE-CAPSULE.md),
substitute app.json for the recipe filename in the respective CLI command.
Each command selects only its own capability and retains all approval flags.
A missing entry is an error. Never replay an uncertain dispatch.

Copy the [Node helper](../examples/capsule-node.mjs) beside your .mjs host.
Supply an absolute installed CLI path and a private environment. These
functions defer execution until called by the host.

```js
import {resolve} from 'node:path';
import {invoke, searchWikipedia} from './capsule-node.mjs';

const file = resolve('app.json');
export const chat = (cli, id, text) => invoke(cli, file, 'reader', id, text);
export const publicSearch = (cli, id, approvedQuery) =>
  searchWikipedia(cli, file, 'reader', id, approvedQuery, 3);
```

Keep separate opaque intent IDs. Chat uses project virtual units. Search
and image count separate provider attempts across projects in the same DB.
There is no pooled balance, fallback, Node image wrapper or remote bundle API.
To roll back, save each recipe separately before installing v1.16.1.
Keep the state DB and existing IDs.
