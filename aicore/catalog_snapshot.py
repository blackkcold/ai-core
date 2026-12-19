"""Opt-in signed display metadata, isolated from provider configuration."""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import re
from importlib.resources import files
from urllib.parse import urlsplit

from .errors import CoreError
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
                 channel: str = "stable", transport: Transport | None = None):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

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

    @staticmethod
    def _result(snapshot: dict, source: str, status: str) -> dict:
        return {**snapshot, "source": source, "status": status,
                "advisory_only": True, "account_entitlement_verified": False}

    def read(self) -> dict:
        """Read last verified or bundled metadata without doing any network work."""
        saved = self._store.catalog_get(self._scope)
        if saved:
            try:
                snapshot, digest = _verify(
                    json.loads(saved["envelope"]), self._public_key, self._channel
                )
                if snapshot["revision"] != saved["revision"] or digest != saved["digest"]:
                    raise CatalogError("cache metadata mismatch")
                return self._result(snapshot, "last_verified", "ok")
            except (CatalogError, ValueError, RecursionError):
                return self._result(copy.deepcopy(self._bundled), "bundled", "cache_invalid")
        return self._result(copy.deepcopy(self._bundled), "bundled", "ok")

    def refresh(self) -> dict:
        """Fetch and verify once, keeping the last good snapshot on any rejection."""
        try:
            # Existing transport enforces HTTPS certificate validation, bounded
            # reads, and no redirects. No provider credentials are forwarded.
            envelope = self._transport.request_json("GET", self._url, timeout=10,
                                                    max_bytes=_MAX_WIRE)
            snapshot, digest = _verify(envelope, self._public_key, self._channel)
        except (CoreError, OSError, CatalogError, ValueError, RecursionError):
            return {**self.read(), "status": "refresh_rejected"}
        outcome = self._store.catalog_accept(
            self._scope, snapshot["revision"], digest, json.dumps(envelope, separators=(",", ":"))
        )
        if outcome == "rejected":
            return {**self.read(), "status": "revision_rejected"}
        # Read back the authoritative winner if another process refreshed at
        # the same time. Do not surface an already superseded candidate.
        return {**self.read(), "status": outcome}
