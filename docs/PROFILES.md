# Operator chat profiles v1

An operator can name an installed model and set a daily attempt limit without
editing the provider registry or running the gateway. A profile is local
configuration for one text turn. The caller supplies a prompt. No profile is
loaded by default. The CLI and embedded Python entry points are the only
consumers. HTTP, MCP, automatic model selection and online catalogs cannot
register or switch profiles.

## Try it

In a new writable directory, use a UTF-8 shell to generate a disabled file.

```sh
ai-core profile example > profile.json
ai-core profile validate profile.json
```

On Windows PowerShell 5 use `ai-core profile example | Set-Content -Encoding utf8 profile.json`.
Validation reads only the file and bundled registry. To use a trusted
[LM Studio server](https://lmstudio.ai/docs/developer/openai-compat) or
another compatible **local, unmetered** implementation, serve the model at
`http://127.0.0.1:1234/v1`. Implement GET /v1/models with data[].id and
POST /v1/chat/completions returning choices[].message.content. No credential
is sent to this local slot. Do not put a paid or untrusted proxy there.
The operator controls the process listening on the port. Protocol compatibility
alone cannot establish where that process sends prompts or what it charges.

List the available IDs with `ai-core models --provider lm-studio-local --refresh`.
Replace the model in the file with an exact ID and enable the profile.
For example, to use Ollama instead, install the model first and save this file
only if the local [tags API](https://docs.ollama.com/api/tags) lists that ID.

```json
{
  "version": 1, "id": "desk", "provider": "ollama-local",
  "region": "local", "model": "qwen3:0.6b",
  "enabled": true, "free_only": true, "daily_limit": 5
}
```

```sh
ai-core profile doctor profile.json
ai-core profile chat profile.json --prompt "Explain this model in one line."
```

Use `--prompt-stdin` instead of `--prompt` for private input. Doctor checks
enablement, environment credential presence and local counters offline.
It can initialize the SQLite file. Exit 2 means blocked or invalid. A ready
report does not confirm network availability, local model presence, account
entitlement, billing or geographic residency. Chat refreshes the local model
list, requires an exact match and rejects known Ollama cloud proxies. Failed
attempts count. There is no automatic retry or fallback.

## Protocol and precedence

The [schema](../contracts/profile/v1/profile.schema.json) describes the eight
required fields. Use one regular UTF-8 file up to 16 KiB. The loader rejects
duplicate keys and unknown fields. Runtime validation additionally reserves
built-in IDs and auto, checks model IDs and enforces integer and route policy.
Use nonsecret labels. The validated description derives protocol, endpoint,
credential environment name, capabilities, documentation and pricing links
from the bundled registry. These links describe the selected adapter. They
do not verify the identity or quality of a replacement server.

| Provider | Region | Chat route | Policy |
| --- | --- | --- | --- |
| lm-studio-local | local | OpenAI-compatible port 1234 | Trusted local server only |
| ollama-local | local | [Ollama chat](https://docs.ollama.com/api/chat) port 11434 | Local model only |
| openrouter | global | OpenAI-compatible | Only [openrouter/free](https://openrouter.ai/docs/guides/routing/routers/free-router) uses the free cloud quota |
| openai, deepseek, other OpenRouter models | global | Registry HTTPS Chat Completions | Metered, disabled by default |

1. A trusted operator selects a file per invocation. An ID is a local budget
   label. Changing the file under the same ID preserves its counter. It never
   shadows a registry entry. No environment variable auto-loads a profile.
2. The reviewed registry fixes network authority and credential binding.
   The file cannot include a secret, choose another environment variable,
   customize headers, launch code, set URLs or import other files. Local
   profiles disable environment HTTP proxies. Remote requests retain the
   existing HTTPS transport. Keep profile paths and state under operator
   control. Never accept a profile or its path from an application request.
3. Both enabled and a positive daily_limit are necessary. The per-ID UTC
   counter accepts 0–10000. A profile reservation covers the entire attempt,
   including failed discovery. The gateway separately reserves the shared
   hosted quota before inference. Changing IDs cannot reset that shared quota.
   Use a single durable AI_CORE_STATE_DB across invocations. The CLI rejects
   transient memory mode for profiles. Separate ledgers cannot coordinate.
4. Hosted routes require the registry-designated environment credential.
   The fixed free cloud route uses AI_CORE_FREE_CLOUD_DAILY_LIMIT. Other
   hosted models require free_only=false and AI_CORE_LLM_DAILY_LIMIT above
   zero. Neither model names nor catalog pricing can unlock paid access.
   Local servers remain a trust decision even with free_only=true.

For embedded use, pass the trusted configuration separately from the prompt.

```python
from aicore import Settings, profiles
from aicore.store import Store

profile = profiles.load_profile("profile.json")
settings = Settings.from_env()
store = Store(settings.state_db)
try:
    report = profiles.doctor(profile, settings, store)
    if report["ready"]:
        print(profiles.chat(profile, "Hello", settings, store))
finally:
    store.close()
```

Disable by setting enabled to false, or restore the previous file and keep
the same ID and database. To roll back the package, follow the
[distribution procedure](DISTRIBUTIONS.md). Previous clients and gateway
requests are unaffected. Profile v1 excludes arbitrary hosted endpoints,
online profile imports, functions, streaming, image generation and executable
plugins. For custom local servers use the documented fixed interface.
