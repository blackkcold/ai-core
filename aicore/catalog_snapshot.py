"""Opt-in signed display metadata, isolated from provider configuration."""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import math
import re
import uuid
from http.client import HTTPException
from importlib.resources import files
from urllib.parse import urlsplit

from .errors import CoreError, UpstreamError
from .registry import RegistryError, get_provider
from .store import Store
from .transport import Transport

_MAX_WIRE = 512_000
_MAX_ROWS = 2_000
_MAX_REVISION = (1 << 63) - 1
_ID = re.compile(r"[A-Za-z0-9_./:+-]{1,180}")
_FEATURES = frozenset({"text", "vision", "tools", "streaming", "reasoning"})
_DOMAIN = b"aicore-model-catalog-v1\x00"


class CatalogError(ValueError):
    """The snapshot was not authenticated, permitted, or well-formed."""


def _unique_json(raw: bytes) -> dict:
    def no_duplicates(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise CatalogError("duplicate catalog field")
        return result

    return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)


def _validated(snapshot: dict, channel: str) -> dict:
    if not isinstance(snapshot, dict) or snapshot.keys() != {
            "schema_version", "channel", "revision", "models"}:
        raise CatalogError("unexpected catalog fields")
    if type(snapshot["schema_version"]) is not int or snapshot["schema_version"] != 1:
        raise CatalogError("unsupported catalog schema")
    if snapshot["channel"] != channel:
        raise CatalogError("catalog channel mismatch")
    revision = snapshot["revision"]
    rows = snapshot["models"]
    if (type(revision) is not int or not 0 <= revision <= _MAX_REVISION
            or not isinstance(rows, list) or len(rows) > _MAX_ROWS):
        raise CatalogError("invalid revision or model list")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"provider", "id", "features"}:
            raise CatalogError("unexpected model metadata")
        provider, ident, features = row["provider"], row["id"], row["features"]
        if not isinstance(provider, str) or not isinstance(ident, str) or not _ID.fullmatch(ident):
            raise CatalogError("invalid provider or model")
        try:
            profile = get_provider(provider)
        except RegistryError as exc:
            raise CatalogError("unknown catalog provider") from exc
        if profile.group == "local":
            raise CatalogError("local inventory is not online metadata")
        if (not isinstance(features, list) or len(features) > len(_FEATURES)
                or any(not isinstance(x, str) or x not in _FEATURES for x in features)
                or len(set(features)) != len(features)):
            raise CatalogError("unsupported display feature")
        identity = (provider, ident)
        if identity in seen:
            raise CatalogError("duplicate model list entry")
        seen.add(identity)
    return snapshot


def _verify(envelope: dict, key: bytes, channel: str) -> tuple[dict, str]:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(envelope, dict) or envelope.keys() != {"payload", "signature"}:
        raise CatalogError("unexpected catalog envelope")
    try:
        if not all(isinstance(value, str) for value in envelope.values()):
            raise CatalogError("invalid signed encoding")
        if len(envelope["payload"]) + len(envelope["signature"]) > _MAX_WIRE:
            raise CatalogError("signed catalog too large")
        payload = base64.b64decode(envelope["payload"], validate=True)
        signature = base64.b64decode(envelope["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(key).verify(signature, _DOMAIN + payload)
        snapshot = _validated(_unique_json(payload), channel)
        if snapshot["revision"] == 0:
            raise CatalogError("revision zero is reserved for bundled metadata")
    except (InvalidSignature, binascii.Error, RecursionError, ValueError) as exc:
        raise CatalogError("invalid signed catalog") from exc
    return snapshot, hashlib.sha256(payload).hexdigest()


def sign_snapshot(snapshot: dict, private_key) -> dict:
    """Release-side helper using a caller-managed Ed25519PrivateKey.

    Never distribute the signing key to a consumer or place it in the repo.
    """
    channel = snapshot.get("channel") if isinstance(snapshot, dict) else None
    if not isinstance(channel, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", channel):
        raise CatalogError("invalid signing channel")
    checked = _validated(snapshot, channel)
    if checked["revision"] == 0:
        raise CatalogError("revision zero is reserved for bundled metadata")
    payload = json.dumps(checked, separators=(",", ":"), sort_keys=True).encode("utf-8")
    envelope = {
        "payload": base64.b64encode(payload).decode("ascii"),
        "signature": base64.b64encode(private_key.sign(_DOMAIN + payload)).decode("ascii"),
    }
    if len(envelope["payload"]) + len(envelope["signature"]) > _MAX_WIRE:
        raise CatalogError("signed catalog too large")
    return envelope


class SignedCatalog:
    """A host-configured HTTPS source and pinned key; no automatic fetches.

    Use a durable Store for anti-rollback across process restarts. A snapshot's
    features are advisory and never drive any actual request or routing.
    """

    def __init__(self, store: Store, *, url: str, public_key: bytes,
                 channel: str = "stable", transport: Transport | None = None,
                 ttl_seconds: int = 3600):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        if type(ttl_seconds) is not int or not 60 <= ttl_seconds <= 86400:
            raise CatalogError("catalog TTL must be 60..86400 seconds")
        self._ttl = ttl_seconds
        target = urlsplit(url)
        if (target.scheme != "https" or not target.hostname or target.port not in (None, 443)
                or target.username is not None or target.password is not None
                or target.fragment or target.query or not target.path.startswith("/")):
            raise CatalogError("catalog source must be a trusted HTTPS file URL")
        if not isinstance(channel, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", channel):
            raise CatalogError("invalid catalog channel")
        if not isinstance(public_key, bytes):
            raise CatalogError("catalog key must be raw Ed25519 public-key bytes")
        Ed25519PublicKey.from_public_bytes(public_key)
        self._store, self._url, self._public_key = store, url, public_key
        self._channel, self._transport = channel, transport or Transport()
        self._scope = hashlib.sha256(
            channel.encode("ascii") + b"\x00" + url.encode("utf-8") + b"\x00" + public_key
        ).hexdigest()
        bundled = json.loads(files("aicore").joinpath("model_catalog.json").read_text(encoding="utf-8"))
        self._bundled = {**bundled, "channel": channel}
        _validated(self._bundled, channel)

    def _cached(self):
        saved = self._store.catalog_get(self._scope)
        if not saved:
            return None
        snapshot, digest = _verify(json.loads(saved["envelope"]), self._public_key, self._channel)
        if snapshot["revision"] != saved["revision"] or digest != saved["digest"]:
            raise CatalogError("cache metadata mismatch")
        return snapshot, digest

    def read(self) -> dict:
        """Verify offline. Local observation times cannot establish publication age."""
        state = self._store.catalog_schedule(self._scope)
        status = "ok"
        try:
            cached = self._cached()
        except (ValueError, RecursionError, TypeError):
            cached, status = None, "cache_invalid"
        snapshot = cached[0] if cached else copy.deepcopy(self._bundled)
        match = cached and cached[1] == state.get("digest")
        seen = state.get("seen") if match else None
        checked = state.get("checked") if match else None
        now = self._store.clock()
        age = "unknown"
        if seen is not None and checked is not None and seen <= checked <= now:
            age = "stale" if now - seen >= 86400 else "recent"
        return {**snapshot, "source": "last_verified" if cached else "bundled", "status": status,
                "advisory_only": True, "account_entitlement_verified": False,
                "first_seen_at": seen, "checked_at": checked, "local_age": age,
                "signature_expires_at": None, "last_refresh": state.get("status"),
                "next_refresh_at": state.get("next"), "requests": 0}

    def refresh(self) -> dict:
        """Spend one shared slot before I/O. Other callers immediately get offline data."""
        token = uuid.uuid4().hex
        with self._store.catalog_update(self._scope) as state:
            now = self._store.clock()
            if now >= state.get("next", 0):
                state.update(owner=token, next=math.ceil(now) + self._ttl, status="pending")
        if state.get("owner") != token:
            return {**self.read(), "status": "deferred"}

        # Bind validators to reverified content. A corrupt cache needs a full GET.
        try:
            cached = self._cached()
        except (ValueError, RecursionError, TypeError):
            cached = None
        headers = {}
        if cached and cached[1] == state.get("digest"):
            saved = state.get("validators", {})
            headers = _conditions({"ETag": saved.get("If-None-Match"),
                                   "Last-Modified": saved.get("If-Modified-Since")})
        validators = {}
        options = {"timeout": 10, "max_bytes": _MAX_WIRE}
        # Older injected request_json adapters may not accept extra keywords.
        if type(self._transport) is Transport:
            options["observe_headers"] = lambda meta: validators.update(_conditions(meta))
            if headers:
                options["headers"] = headers
        else:
            headers = {}
        retry_at = 0
        outcome = "refresh_rejected"
        try:
            envelope = self._transport.request_json("GET", self._url, **options)
            snapshot, digest = _verify(envelope, self._public_key, self._channel)
            outcome = "verified"
        except UpstreamError as exc:
            if exc.status_code == 304 and headers:
                outcome = "not_modified"
            elif exc.retry_after:
                retry_at = exc.retry_at or math.ceil(self._store.clock()) + exc.retry_after
        except (CoreError, HTTPException, OSError, ValueError, RecursionError):
            pass

        with self._store.catalog_update(self._scope) as current:
            if current.get("owner") != token:
                outcome = "superseded"
            else:
                now = int(self._store.clock())
                if outcome == "verified":
                    outcome = self._store.catalog_accept(
                        self._scope, snapshot["revision"], digest, json.dumps(envelope, separators=(",", ":")))
                    if outcome == "rejected":
                        outcome = "revision_rejected"
                    else:
                        if current.get("digest") != digest:
                            current["seen"] = now if outcome == "updated" else None
                        current.update(digest=digest, validators=validators)
                elif outcome == "not_modified":
                    try:
                        if self._cached() != cached:
                            outcome = "refresh_rejected"
                    except (ValueError, RecursionError, TypeError):
                        outcome = "refresh_rejected"
                if outcome in ("updated", "unchanged", "not_modified"):
                    current.update(checked=now, failures=0)
                else:
                    failures = min(12, current.get("failures", 0) + 1)
                    delay = min(86400, self._ttl * 2 ** (failures - 1))
                    deadline = max(current["next"], math.ceil(self._store.clock()) + delay, retry_at)
                    current.update(failures=failures, next=min(_MAX_REVISION, deadline))
                current.update(owner=None, status=outcome)
        return {**self.read(), "status": outcome, "requests": 1}


def _conditions(meta):
    """Only bounded validators may cross the HTTP boundary."""
    headers = {}
    tag = meta.get("ETag")
    date = meta.get("Last-Modified")
    if isinstance(tag, str) and re.fullmatch(r'(?:W/)?"[!#-~]{0,240}"', tag):
        headers["If-None-Match"] = tag
    if isinstance(date, str) and re.fullmatch(
            r"[A-Za-z]{3}, [0-9]{2} [A-Za-z]{3} [0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} GMT", date):
        headers["If-Modified-Since"] = date
    return headers
