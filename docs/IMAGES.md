# Image generation v1

Run `ai-core image capabilities` or `Core.image_capabilities()` offline. This
describes one adapter. It cannot establish account access, model quality or
availability. A vision input or function-calling flag does not imply generation.

The [OpenAI Images API](https://developers.openai.com/api/reference/resources/images/methods/generate)
and [image guide](https://developers.openai.com/api/docs/guides/image-generation)
document POST /v1/images/generations and data[0].b64_json. This adapter
requests one 1024x1024 PNG at low quality with `gpt-image-2.6-flare`.
The bundled openai registry entry fixes the global HTTPS origin and
OPENAI_API_KEY binding. There is no catalog override, proxy model selection,
retry, other provider or free fallback.

## Direct use

**The following submission can incur charges.** Check [pricing](https://openai.com/api/pricing/)
and account limits first. Use a trusted private working directory, a durable
absolute AI_CORE_STATE_DB path and an environment credential supplied by
your secret manager. Put just the reviewed text in a UTF-8 prompt file.
For a POSIX shell, authorize at most one dispatch per UTC day in that ledger.

```sh
export AI_CORE_IMAGE_DAILY_LIMIT=1
ai-core image generate --provider openai --model gpt-image-2.6-flare --approve-paid < prompt.txt
```

The CLI reads stdin only. It creates a new random image-*.png in the current
directory and prints metadata. No caller-supplied filename, URL, prompt or
image payload is printed. Use a writable directory with sufficient space.
Local write failures after dispatch may leave a partial file and still cost money.

In Python the trusted host sets its own limit explicitly. By default both
limits are zero. Never forward request fields into the approval parameters.

```python
from aicore import Core, Settings
from aicore.images import ImageRequest, image_tool

def review_and_submit(core, proposal, confirm_paid):
    # Ask the operator to review this exact text and the independent paid route.
    # Render the proposal as untrusted plain text.
    if confirm_paid(proposal, core.image_capabilities()) is True:
        return core.generate_image(proposal, approved=True, free_only=False)

def direct(prompt, confirm_paid):
    with Core(Settings.from_env(), image_daily_limit=1) as core:
        proposal = ImageRequest("openai", "gpt-image-2.6-flare", prompt)
        return review_and_submit(core, proposal, confirm_paid)
```

## Optional tool bridge

For durable operation IDs and a separate execution receipt, use the [image capsule](IMAGE-CAPSULE.md). The direct example below leaves replay protection to the host.

Offer `tools=[image_tool()]` only to a text model that supports function calls.
Use a complete non-streaming reply. The [tool contract](../contracts/image/v1/tool.json)
accepts only prompt text. A host can review the immutable parsed value without
re-reading mutable arguments. A free text turn grants no image permissions.

```python
def review_reply(core, reply, confirm_paid):
    calls = reply["choices"][0]["message"].get("tool_calls") or []
    if len(calls) != 1:
        return None
    proposal = ImageRequest.from_tool(calls[0], provider="openai",
                                      model="gpt-image-2.6-flare")
    return review_and_submit(core, proposal, confirm_paid)
```

Only a normalized function call with an ID and JSON string arguments is
accepted. Unsupported calls fail closed. There is no automatic dispatch,
tool loop, attachment upload, result forwarding or webpage instruction handler.
Hosts must enforce their own approval UI and prevent repeated approvals.
Do not expose this local authority through untrusted requests. HTTP and MCP
would require separate per-project image permissions, budgets and result
ownership before enabling remote access.

## Limits and recovery

- One nonblank prompt up to 4000 characters. The host controls the model.
  Any unrecognized route or free-only request is blocked. The only supported
  route is always treated as metered. Actual invoice amounts are unknown.
- The SQLite image:global counter reserves an attempt before submission.
  A positive cap up to 10000 is independent of text token and search limits.
  A single durable ledger is necessary across processes. No monetary cap
  is implied. Failures and cancellation after reservation consume an attempt.
- Python accepts a threading.Event via cancel and a timeout of 1–120 seconds
  (default 120). Cancellation and elapsed deadline checks are cooperative
  before and after synchronous I/O. The transport uses socket timeouts.
  Neither interrupts an active provider job or guarantees a refund.
- Responses are bounded to 12 MB JSON and one PNG up to 8 MiB. Core checks
  base64, PNG structure, checksums, dimensions and bounded raster inflation
  for noninterlaced 8-bit RGB/RGBA. It never fetches result URLs. Original
  PNG bytes including metadata are returned in result.png. Treat them as
  untrusted input to a patched viewer. This is not a metadata sanitizer.
- Protect prompts, tool arguments, files and bytes in the host. The attempt
  ledger stores status and counters. Core does not log prompts or payloads.
  Errors use CoreError subclasses. Check the ledger before any manual retry.
- Disable by restoring a zero limit or withholding approval. Retain the
  database across [package rollback](DISTRIBUTIONS.md) to v1.6.0.
