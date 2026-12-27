# Give a text model an image proposal path

A text model with function calling can propose a picture. A trusted Python
host reviews one complete suggestion and can submit a separate paid image
request. A host without tool support can collect a separate, user-authored
description instead. No chat transcript, attachment, search result, URL
fetch, automatic execution, fallback or reply to the text model is required.

The preview uses the [existing Images adapter](IMAGES.md). Its single route
is metered. Account access and final cost are unknown. There is no model
download, daemon, new package dependency or remote capsule API.

## Inspect offline

In a UTF-8 shell with AI Core installed, start in a private directory.

```sh
ai-core capsule image-example > image.json
ai-core capsule doctor image.json
```

Windows PowerShell 5.1 can write the recipe with
`ai-core capsule image-example | Set-Content -Encoding utf8 image.json`.
The plan validates the fixed route and shows the exact model, image format,
metered classification and prerequisites. These commands do not open a
database, check a credential or send requests. A recipe cannot grant approval.

## Review a proposal in Python

Offer `tools=[image_tool()]` only to a model that supports it. Pass a final
normalized non-streaming Chat Completions reply to the host. Never turn a
partial stream, free text, a refusal or an arbitrary webpage into a call.

For a final typed ChatCompletion from OpenAI Python 2.15.0, use the
[host serialization tested here](CONSUMER-CHECKS.md) before the example below.
The default dump may include a null legacy function_call. Never strip a
non-null legacy call or override a refusal to make a reply pass.

```python
reply = completion.model_dump(exclude_none=True)
```

```python
from contextlib import closing
from aicore import capsule
from aicore.images import image_tool
from aicore.store import Store

def review_image(reply, job_id, db_path, confirm_paid):
    recipe = capsule.image_example()
    proposal = capsule.image_proposal(recipe, reply)
    with closing(Store(db_path)) as db:
        return capsule.image(recipe, proposal, store=db, project="reader",
                             request_id=job_id, daily_limit=1, free_only=False,
                             confirm_paid=confirm_paid)
```

**The host function above can incur charges.** Supply a trusted synchronous
callback taking the frozen ImageRequest and a review dictionary. Show the
full request.prompt as untrusted plain text and the candidate provider,
model, size, quality, cost class, project, request ID and limit in a private
review surface. Ask for affirmative paid approval each time. Return the
literal boolean True only after approval. Never use the model or a field
from its response as the approver. Avoid logging proposals and callbacks.

Only the proposed prompt is extracted. It can itself contain private text,
links or instructions. If unsafe, decline and collect a new description.
For a host-authored request construct `ImageRequest("openai", images.MODEL, text)`
from aicore.images and repeat review. No URL or file is dereferenced.
The host must supply a trusted durable absolute database path, an opaque
stable ID per intent and OPENAI_API_KEY via its secret manager. The model's
tool ID grants no authority. The default daily limit is zero, free_only
defaults to True and no approval callback is installed.

On completion, read result["output"].png privately. Keep result["receipt"]
separate. On rejection, cancellation, uncertainty or failure there are no
image bytes in the result. Invalid recipes, tools and bindings can raise
InvalidRequest before admission. The parser requires one normalized choice
with finish_reason tool_calls and a single complete image_generate function.
It cannot authenticate a fabricated conversation or reconstruct missing
upstream events. The host must ensure finality.

## Submit separately reviewed text from the CLI

**This example can incur charges.** Use only a trusted private working
directory and a separately reviewed UTF-8 text file. Do not pipe model or
tool output directly into this command. The CLI does not perform a second
interactive confirmation. The operator supplies the exact route and flags.

```sh
export AI_CORE_STATE_DB="$PWD/state.db"
export AI_CORE_IMAGE_DAILY_LIMIT=1
ai-core capsule image image.json --project reader --request-id picture-1 \
  --provider openai --model gpt-image-2.6-flare --approve-paid \
  --reviewed-prompt-stdin < reviewed.txt
```

CLI exit 0 returns JSON with a separate randomly named PNG file reference.
Exit 2 can return a failure receipt or reject invalid arguments without
JSON. A write failure can leave a partial file. Review local state before
any further action. Treat PNG data and metadata as untrusted.

## Receipt and recovery

- requests describes the local POST attempt. The route is the requested
  provider and model. A validated PNG does not establish vendor identity,
  pricing or an invoice. Price remains null.
- delivery distinguishes not_sent, unknown and validated_png for this
  invocation. The status can be cancelled or deadline even when a late
  image validated. The result is then withheld. A local output_failed
  never authorizes another submission.
- The existing image:global UTC daily count spans projects and direct
  image callers on the same database. Configure a consistent ceiling across
  callers. Project and host intent ID identify one capsule reservation
  atomically. A reserved ID cannot dispatch again, even after a process
  crash. A repeated call can still reach host review before duplicate
  detection. A changed ID, project, database or legacy direct call is
  outside that protection. Never remint an ID to retry uncertain delivery.
- Attempts consume one count once reserved, including failures. A storage
  interruption can make the count unknown. Cancellation via threading.Event
  and the 1–120 second execution deadline are cooperative. Human review is
  outside the execution timeout. Neither timeout nor cancellation guarantees
  an upstream stop or refund. After process loss, inspect the shared ledger
  and any available provider records before a new decision.
- Disable by withholding approval or restoring a zero limit. Keep the
  database when reinstalling v1.15.0. Legacy direct image APIs share the
  counter but cannot enforce this capsule's operation identity.

## Cross-capability review

| Preview | Input and authorization | Cost unit | Output |
|---|---|---|---|
| [chat.private](CAPSULE.md) | Private prompt, local tag and bound project | Reserved virtual units | Local text |
| [search.wikipedia](SEARCH-CAPSULE.md) | Separately public query, permitted source and cap | Search attempts | Evidence IDs and hits |
| image.generate | Reviewed description, exact paid route and approval | Image attempts | Validated PNG |

All three offer offline planning and separate receipts. Each has its own
invocation boundary. No implicit content sharing or shared monetary balance.
The existing Node helper covers chat and search only. The v1.14.1 desktop
experiment is chat-only. HTTP and MCP cannot invoke these recipes.

[Unit cases](../tests/test_image_capsule.py) and [installed probes](../ci/image_capsule_smoke.py)
use synthetic data. No live image call or provider account was tested.
The next useful validation is an independent application integrating a real
text model's final tool envelope with its own approval and recovery flow,
using a simulated image endpoint. Record setup time, failed integrations,
unexpected outbound calls and replay after host restart. Include cancellation
and a full disk. These fixtures cannot measure external developer adoption.
