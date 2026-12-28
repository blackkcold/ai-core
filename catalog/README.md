# Stable advisory catalog

Opt in from a trusted host with AI Core 1.18.0 and its signed-catalog extra.
Keep the URL, channel and raw Ed25519 public key in host configuration.
Confirm the raw public key SHA-256 independently before pinning it.

```python
from base64 import b64decode
from contextlib import closing
from aicore.catalog_snapshot import SignedCatalog
from aicore.store import Store

with closing(Store("host.db")) as db:
    reader = SignedCatalog(db, channel="stable",
        url="https://raw.githubusercontent.com/blackkcold/ai-core/main/catalog/stable/models.json",
        public_key=b64decode("60q5U3VHtBIWy7RcPTBwXmQNYy32tgztAKC4o9Lvw6o="))
    print(reader.read())     # offline, bundled or last verified
    print(reader.refresh())  # explicit, shared TTL in 1.18
```

Key ID `aicore-stable-a50345f2e0b6c663`
SHA-256 `a50345f2e0b6c6636a85385469284f1767871a1ba49f7cfe928654a937519850`

[Manifest](stable/manifest.json) records the current hashes for review.
It is unsigned. Never fetch a trust anchor from the feed. Only the domain-separated
payload in [models.json](stable/models.json) is signed. Display only. No model
activation, execution permissions, price, entitlement or availability follows.

Revision 1 (2026-12-28) retains the [bundled Command Code identity](https://github.com/blackkcold/ai-core/blob/db1bd3d9a5d4af1f7fd675abeaedcd0e25f744e0/aicore/model_catalog.json)
and adds [DeepSeek](https://api-docs.deepseek.com/) and
[Gemini](https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash-lite)
direct IDs. The whole list replaces the bundled view. All feature lists are
empty, including the prior text label. No aggregated prices were imported.

V1 has no signed expiry. Local age measures observation, not issuance.
Preserve host state. For the same URL, channel and pin, a verified revision
blocks lower revisions and conflicting same-revision data. A new host or a
reset cache lacks that history and may receive an older valid document.
Check the expected revision on first use. Inspect source, status and age
before display. On errors retain last verified data or use the bundled view.
Correct errors by reviewing and signing a higher revision. The owner controls
issuer custody and recovery. On compromise stop refreshing, revoke the pin
out of band and require owner approval for rotation and a new trusted baseline.
