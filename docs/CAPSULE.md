# Private chat from an empty directory

Use `chat.private` for a single text prompt to one exact local Ollama model.
This is an additive `preview-1` recipe for trusted Python and CLI hosts.
It requires no daemon from AI Core and adds no runtime dependency. Existing
Profile v1, budget commands, ordinary chat and network APIs remain independent.

## Try the CLI

Install AI Core in a Python 3.11+ virtual environment. Work in a new private
directory. Replace `llama3.2:latest` with an exact installed local tag.
The first two commands work without a model or database.

```sh
ai-core capsule example --model llama3.2:latest > private.json
ai-core capsule doctor private.json
ai-core budget configure --project reader --model llama3.2:latest --ceiling 500 --max-output 64
echo hello | ai-core capsule invoke private.json --project reader --request-id job-1 --prompt-stdin
```

In Windows PowerShell 5.1 use this first command to write UTF-8.

```powershell
ai-core capsule example --model llama3.2:latest | Set-Content -Encoding utf8 private.json
```

For a preconfigured host, reuse the recipe and project and run only the last
command with a fresh ID for a new intent. Never retry an uncertain call with
a fresh ID. Use `ai-core budget status --project reader --attempt job-1` for
recovery. Re-use of an existing attempt refuses dispatch, including after
release or reversal. Keep the same durable database, preferably an absolute
local AI_CORE_STATE_DB path. The CLI default is relative to the working directory.

## Embed in Python

This example uses a separate database. An operator configures each project
once. A host retaining an existing budget passes that object directly to invoke.

```python
from contextlib import closing
from aicore import capsule
from aicore.budget import ProjectBudget
from aicore.store import Store

recipe = capsule.example("llama3.2:latest")  # or capsule.load("private.json")
print(capsule.plan(recipe))
with closing(Store("reader.db")) as store:
    budget = ProjectBudget(store, "reader")
    budget.configure("llama3.2:latest", ceiling=500, max_output=64)
    result = capsule.invoke(recipe, "hello", budget=budget, request_id="job-1")
    print(result["receipt"])
    if result["receipt"]["status"] == "completed":
        print(result["output"])
```

## What is verified

`plan` and `doctor` perform the same offline check. They validate the fixed
capability, loopback adapter, explicit tag syntax and output constraint.
They explain why auto, cloud and streaming are excluded. Availability is
unknown until runtime. No installation, model download, credential lookup,
account check, pricing refresh or automatic fallback occurs.

A bounded UTF-8 JSON file accepts only version, capability, privacy, provider,
budget unit, model and max_output. The latter ranges from 1 to 8192 tokens.
Model syntax permits an optional namespace and requires a tag. A tag does
not attest model weights. Keep the daemon and files under operator control.
No project, URL, key, tool, code or authorization belongs in the recipe.
Bind the project and stable opaque request ID in trusted host code. Never
use sensitive identifiers. Do not expose host management methods to callers.

Invocation uses the existing [virtual budget](BUDGETS.md) and unmetered
loopback route. It reserves one plus the declared cap before exact local
discovery, then attempts at most one non-streaming POST. The model must
match the project and its cap. A preflight rejection releases the hold.
A failed or incomplete dispatch can retain the hold for manual review.
Only verified terminal usage settles automatically. No paid route is supported.

## Reading a result

The separate receipt includes phase, attempt count for this invocation,
host request ID, deadline allowance, elapsed time and route evidence.
Dispatch intent indicates possible execution. Only a final matching model
with valid counts supplies usage. Monetary price remains unknown. Null
amounts never stand for zero. The receipt excludes the prompt and answer.
The CLI prints the answer separately in the same JSON object. Do not log
the whole object. No additional receipt table or response cache is created.

Only completed returns CLI exit 0 on invocation. Partial output from a length
limit returns exit 2. Duplicates, budget denials, failed preflight, unsupported
responses, cancellation, deadline and unresolved usage also exit 2. Invalid
files, host arguments and initialization errors can fail before a receipt
exists. No tool call is executed. Inspect the existing journal after a crash.

The host timeout (1–300 seconds, default 60) is a single monotonic allowance
from invoke admission, excluding CLI startup, input and database opening.
The guard checks before network operations, caps socket timeouts to remaining
time and checks again after settlement. A Python cancellation Event is
cooperative. Blocking I/O or SQLite waits can outlive the allowance. Neither
cancellation nor a timeout proves the daemon stopped. A late valid completion
is still accounted for and its output withheld. No hard wall-clock preemption.

To roll back, stop new invocations, keep the project DB and inspect holds
with v1.13 budget commands. Never silently switch the call to ordinary chat.
See the [design record and acceptance cases](ADR-CAPSULE.md).
