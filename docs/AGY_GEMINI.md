# Google Antigravity CLI Gemini provider

## Scope

AI Core exposes the official Google Antigravity CLI as the distinct `agy` provider for Gemini model slugs only. This is an account/subscription route, separate from the existing `gemini` API provider, which continues to use `GEMINI_API_KEY`. AI Core does not read or pass API keys. The route is never selected by the free or `auto` provider flow; model access and quotas depend on the Antigravity account and plan.

## Delivery plan

1. Register `agy` as a non-default CLI provider and preserve the existing Gemini API profile.
2. Add explicit, cached `agy models` discovery using its documented text output; do not probe at startup or in background work. Fall back to manual model entry when unavailable or unrecognized.
3. Route text-only, non-streaming Gemini chats through the official headless CLI with file, command, URL, and MCP tools denied; validate requests before reserving budget.
4. Wire capabilities and shared paid-budget accounting through HTTP, MCP, CLI, and multilingual setup examples without changing existing providers.
5. Update the manifest and English/Chinese usage guides; verify with offline mocks only.

## Setup and use

Install the official Antigravity CLI and sign in through its supported OS keyring flow. AI Core launches it with a temporary `HOME` and empty working directory, so it does not load user settings, hooks, plugins, project instructions, or credential files. This integration supports native OS keyring login only; authentication that requires a token file in the normal home directory or an environment API key is unsupported. AI Core does not extract tokens.

Use an explicit model catalog request, or provide an exact Gemini slug from `agy models` manually:

```sh
ai-core models --provider agy
export AI_CORE_LLM_DAILY_LIMIT=3
printf '%s' 'Hello from AI Core' | ai-core chat --provider agy \
  --model gemini-4-hydrogen-medium --reasoning-effort auto --prompt-stdin
```

A non-`auto` effort is accepted only when the account-visible catalog or official documentation verifies that exact model's supported levels. A manually entered slug without known model capabilities supports `auto` only. The model list and any quota remain subject to the signed-in account and its plan. Setting the AI Core daily limit enables billable/plan-backed requests against the shared model-call budget; local counters are not an Antigravity invoice.

The AI Core CLI, HTTP and MCP interfaces return one normalized response. They reject streaming, tool calls, local file/context access, command execution, URL actions, MCP tools, and parameters with no verified CLI mapping. Non-Gemini and Orchestrator entries are excluded.

Official references: [Antigravity CLI command reference](https://antigravity.google/docs/cli/reference/), [headless mode](https://antigravity.google/docs/cli/headless/), [model selection](https://antigravity.google/docs/models/), [authentication](https://antigravity.google/docs/install/), [permissions](https://antigravity.google/docs/permissions/).
