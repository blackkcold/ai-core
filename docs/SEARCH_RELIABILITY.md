# Search, storage, and MCP reliability

## Short plan

1. **Search**: inspect cache keys, provider retries, quotas, and concurrency. Add all result-shaping options to cache identity; coalesce identical in-process requests by key; cap active provider calls while keeping unrelated work outside the registry lock; cool down providers after transient failures.
2. **Store**: normalize expanded filesystem paths before both directory creation and SQLite connection. Remove expired cache entries with bounded cleanup; leave quota and usage history untouched.
3. **MCP**: align chat tool fields with the current gateway (`reasoning_effort`, `session_id`) and share the model catalog cache. Validate malformed parameter shapes as safe invalid-parameter/tool errors.
4. **Offline verification**: add mock-only regression coverage for cache-key separation, request coalescing, provider concurrency/cooldown, expanded paths, cache expiry cleanup, and MCP schema/dispatch. Do not call search or model APIs.

## Implementation checklist

- [x] Scoped changes and mock coverage complete.
- [x] Offline tests and static diff review complete.
- [x] Only the search, store, MCP files, this plan, and their focused tests are staged for local commit.
