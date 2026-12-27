# Offline consumer checks, 2026-12-27

Two independent example hosts in fresh directories on cloud Linux, CPython 3.12.16, official v1.16.0 wheel verified with SHA-256. No Core edits. Local wheel install took 0.42 s in a new venv. Single wall-clock observations exclude authoring, venv creation and wheel download. Socket connections and DNS were blocked. Use only synthetic data and dummy credentials with interception in place.

1. [Python image host](IMAGE-CAPSULE.md). Install openai==2.15.0 in the host only (16.94 s including dependencies). Return a complete, single tool choice through HTTPX MockTransport to chat.completions.create with image_tool(). Pass the typed result to the capsule as below. Review exact text, provider, model and independent daily limit in host code. Substitute a synthetic PNG at urllib. One mock chat, zero image sends on denial, one on approval and none on duplicate. Total process 0.78 s.
2. [Node 24.24.0 host](../examples/capsule-node.mjs). Generate the search recipe (149 ms), doctor (161 ms, zero requests), then call searchWikipedia with absolute CLI and recipe paths, operator limit and durable DB. Intercept urllib in the test environment before enabling Wikipedia. Two identical hits produced one evidence ID (132 ms). A 429 took 118 ms. A new project and intent using that DB was blocked immediately (150 ms). Two synthetic GETs overall. This immediate check alone cannot establish cooldown duration. See [fake clock tests](../tests/test_retry_after.py).

```python
proposal = capsule.image_proposal(recipe, completion.model_dump(exclude_none=True))
```

One of two hosts worked on first serialization. Default model_dump() included a null legacy function_call and failed closed. Both worked with the documented host normalization. A separate in-memory search probe also failed as required until bound to a file. No new developer adoption measured. A third target, NewsBar, was unavailable for checkout and macOS execution here. No live authentication, inference, Wikipedia, Node image bridge, remote capsule or native device was tested.

The v1.16.0 Python search probe observed 60 seconds for a date 90,001 seconds ahead and 3,600 seconds for both 7,200 and 90,001 numeric seconds. Later five-second waits replaced all three. The patch tests durable deadlines across two SQLite connections per [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.3) and the [Wikimedia usage policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_API_Usage_Guidelines#API).
