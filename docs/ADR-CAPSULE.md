# Decision record — a small local capability runtime

2026-12-27 · Preview scope in v1.14

Applications need to state intent once, inspect candidate constraints before
sending content, and distinguish a rejected request from a possible dispatch.
The portable part is a strict declaration. Authority stays with the host.
The first vertical slice is chat.private in Python and CLI. Both use the
same planner and invocation function, existing file reader, ProjectBudget,
ChatGateway and local transport. A plan never probes a provider. An invocation
returns evidence separately from output. [Try it](CAPSULE.md).

Existing HTTP/MCP operations, SDKs and Profile v1 retain their own interfaces
and policy boundaries. This decision introduces no general gateway protocol,
management server, routing DSL, dynamic code or payment service.

## Evidence and regression cases

These public reports are design inputs from other projects. They include
resolved issues and unconfirmed reports. They do not establish defects in
AI Core. The last column distinguishes current checks from future work.

| Developer problem | Public examples | Acceptance boundary |
|---|---|---|
| Lost response after dispatch or tool replay on fallback | [LiteLLM 55036](https://github.com/BerriAI/litellm/issues/55036), [42955](https://github.com/BerriAI/litellm/issues/42955) | Current duplicate and interrupt tests require one POST. Future failover must prove no dispatch and reserve each new attempt. |
| Missing cache usage or ambiguous reported zero | [LiteLLM 36168](https://github.com/BerriAI/litellm/issues/36168), [48937](https://github.com/BerriAI/litellm/issues/48937) | Current missing usage retains the hold. Keep estimates, provider reports and invoice evidence separate in later adapters. |
| Early tool execution or ignored tool choice | [LangChain 38682](https://github.com/langchain-ai/langchain/issues/38682), [Ollama 17921](https://github.com/ollama/ollama/issues/17921) | No automatic tools. A future tool bridge needs final arguments, schema validation, explicit consent and side-effect deduplication. |
| Per-operation timeout and incomplete cancellation | [OpenAI Python 2599](https://github.com/openai/openai-python/issues/2599), [MCP Python 2507](https://github.com/modelcontextprotocol/python-sdk/issues/2507) | Current guard shares one allowance and distinguishes late usage. Test adapter cancellation propagation per SDK version before claiming it. |
| Model defaults and response shape vary | [Vercel AI 17798](https://github.com/vercel/ai/issues/17798), [13703](https://github.com/vercel/ai/issues/13703) | Current exact tag and text only. Future adapters need typed fixtures for arrays, thinking and unsupported capabilities. |
| Discovery and execution settings diverge | [Open WebUI 31487](https://github.com/open-webui/open-webui/issues/31487), [27340](https://github.com/open-webui/open-webui/issues/27340), [configuration discussion](https://github.com/open-webui/open-webui/discussions/22777) | One local binding today. Future keyed adapters must share region, identity and auth binding across discovery and execution. Diagnose container loopback independently. |
| Vector validity and multimodal context | [Ollama 17878](https://github.com/ollama/ollama/issues/17878), [LangChain 38186](https://github.com/langchain-ai/langchain/issues/38186) | Future only. Validate dimension, finite values and zero vectors, preserve space identity and typed inputs. Never silently mix embedding spaces. |

Current evidence lives in [unit tests](../tests/test_capsule.py) and
[installed examples](../ci/budget_smoke.py). The latter measure first result
from separate empty directories with one local lookup and one POST each.
No inference quality, account eligibility or production readiness follows.

## Later decisions

Test clean Python and OpenAI-compatible Python/TypeScript clients, Node stdio,
packaged desktop sidecars, web BFF and MCP as separate scenarios. Include
failed and unverified scenarios in the denominator. Track no-Core-edit success
and one-step reuse of an already configured host separately. The 90% target
requires representative external developers. Record setup time, steps,
package size, startup, outbound count, privacy, holds, duplicate effects and
receipt parity. Real mobile devices require separate native or remote tests.

Future search and image bridges must preserve evidence provenance and explicit
approval. Keep signed or stale metadata advisory. Evaluate external adapters
and optional UI separately. Further protocol and trust changes need review.

Background references include [router controls](https://docs.litellm.ai/docs/router/learn/concepts),
[provider selection](https://openrouter.ai/docs/guides/routing/provider-selection),
[provider registries](https://ai-sdk.dev/docs/ai-sdk-core/provider-management),
[declarative providers](https://wiki.metacubex.one/en/config/proxy-providers/)
and the [MCP specification](https://modelcontextprotocol.io/specification/2026-07-28).
