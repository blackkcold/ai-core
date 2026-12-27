"""Deterministic retrieval evidence. Digests identify data, not truth."""
import hashlib
import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def _canonical(url: str) -> str:
    p = urlsplit(url)
    qs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
          if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((p.scheme, p.netloc.lower().removeprefix("www."), p.path.rstrip("/") or "/",
                       urlencode(sorted(qs)), ""))


def evidence_id(hit: dict) -> str:
    """Hash a fixed tuple of displayed evidence, independent of dict ordering."""
    fields = [hit[k] for k in ("provider", "rank", "url", "title", "snippet",
                               "published_at", "inline_content")]
    encoded = json.dumps(fields, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def merge_hits(rows: list[dict], limit: int) -> list[dict]:
    """Preserve provider priority and original rank, even for duplicate URLs."""
    selected = {}
    for row in rows:
        key = _canonical(row["url"])
        if key not in selected:
            if len(selected) >= limit:
                continue
            selected[key] = {**row, "evidence_id": evidence_id(row), "sources": []}
        selected[key]["sources"].append({k: row[k] for k in ("provider", "rank", "url")})
    return list(selected.values())
