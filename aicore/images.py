"""One explicit, metered image dispatch. No ambient tool runner or URL loader."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import os
import struct
from threading import Event
import time
import zlib

from .errors import BudgetExceeded, CoreError, InvalidRequest, MissingCredential, ProviderUnavailable, UpstreamError
from .models import credential_headers
from .registry import get_provider
from .store import DuplicateAttempt, Store
from .transport import Transport

MODEL = "gpt-image-2.6-flare"
LIMIT = 8 * 1024 * 1024
BUCKET = "image:global"


class ImageCancelled(CoreError):
    code = "image_cancelled"
    status = 409


class ImageTimeout(CoreError):
    code = "image_timeout"
    status = 504


def capabilities() -> dict:
    p = get_provider("openai")
    return {"version": 1, "capability": "image.generate", "provider": p.id,
            "model": MODEL, "size": "1024x1024", "quality": "low", "output_format": "png",
            "mime": "image/png", "n": 1, "cost": "metered", "pricing": p.pricing,
            "endpoint": p.endpoint("global") + "/images/generations", "auth_env": p.key_env}


def image_tool() -> dict:
    """Offer only to text models that support function calling."""
    return {"type": "function", "function": {
        "name": "image_generate", "description": "Propose one image for operator review.",
        "parameters": {"type": "object", "properties": {"prompt": {
            "type": "string", "minLength": 1, "maxLength": 4000}},
            "required": ["prompt"], "additionalProperties": False}}}


def _unique(pairs):
    if len(pairs) != 1:
        raise InvalidRequest("expected one prompt field")
    return dict(pairs)


@dataclass(frozen=True)
class ImageRequest:
    provider: str
    model: str
    prompt: str = field(repr=False)

    def __post_init__(self):
        if (type(self.provider) is not str or type(self.model) is not str
                or self.provider != "openai" or self.model != MODEL):
            raise InvalidRequest("unsupported image route")
        if (type(self.prompt) is not str or len(self.prompt) > 4000 or not self.prompt.strip()
                or any(0xd800 <= ord(c) <= 0xdfff for c in self.prompt)):
            raise InvalidRequest("expected 1..4000 characters of prompt text")

    @classmethod
    def from_tool(cls, call: dict, *, provider: str, model: str) -> ImageRequest:
        """Parse a single normalized function call into an inert, reviewable value."""
        if (not isinstance(call, dict) or set(call) != {"id", "type", "function"}
                or call["type"] != "function" or not isinstance(call["id"], str)
                or not 1 <= len(call["id"]) <= 256):
            raise InvalidRequest("expected one complete image function call")
        fn = call["function"]
        if (not isinstance(fn, dict) or set(fn) != {"name", "arguments"}
                or fn["name"] != "image_generate" or not isinstance(fn["arguments"], str)
                or len(fn["arguments"]) > 50000):
            raise InvalidRequest("unsupported image tool")
        try:
            args = json.loads(fn["arguments"], object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise InvalidRequest("invalid image arguments") from None
        if not isinstance(args, dict) or set(args) != {"prompt"}:
            raise InvalidRequest("expected only prompt")
        return cls(provider, model, args["prompt"])


@dataclass(frozen=True)
class ImageResult:
    png: bytes = field(repr=False)
    provider: str = "openai"
    model: str = MODEL
    mime: str = "image/png"


def _png(data: bytes) -> bool:
    """Bound the PNG raster and check framing without rendering or rewriting provenance."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > LIMIT:
        return False
    pos = 8
    compressed = bytearray()
    ended = False
    for index in range(2048):
        if pos + 12 > len(data):
            return False
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[pos+4:end]) != struct.unpack_from(">I", data, end)[0]:
            return False
        chunk = data[pos+8:end]
        pos = end + 4
        if index == 0:
            if kind != b"IHDR" or size != 13:
                return False
            width, height, depth, color, method, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if (width, height, depth, method, filt, interlace) != (1024, 1024, 8, 0, 0, 0) or color not in (2, 6):
                return False
            stride = 1 + width * (3 if color == 2 else 4)
        elif kind == b"IDAT" and not ended:
            compressed.extend(chunk)
        elif kind == b"IEND":
            if size or pos != len(data) or not compressed:
                return False
            decoder = zlib.decompressobj()
            raster = decoder.decompress(compressed, stride * height + 1)
            return (decoder.eof and not decoder.unused_data and len(raster) == stride * height
                    and all(x <= 4 for x in raster[::stride]))
        elif kind.isalpha() and kind[0] & 32 and kind not in (b"acTL", b"fcTL", b"fdAT"):
            ended = ended or bool(compressed)
        else:
            return False
    return False


def _decode(payload: dict) -> ImageResult:
    items = payload.get("data")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise ValueError
    item = items[0]
    for obj in (payload, item):
        if ("url" in obj or "error" in obj or obj.get("output_format", "png") != "png"
                or obj.get("mime_type", "image/png") != "image/png"
                or obj.get("mime", "image/png") != "image/png"
                or obj.get("size", "1024x1024") != "1024x1024"):
            raise ValueError
    encoded = item.get("b64_json")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((LIMIT + 2) // 3):
        raise ValueError
    data = base64.b64decode(encoded, validate=True)
    if not _png(data):
        raise ValueError
    return ImageResult(data)


@dataclass
class _Attempt:
    """Transient capsule observations. Only the existing attempt row is durable."""
    project: str
    request_id: str
    reserved: bool | None = False
    dispatched: bool = False
    validated: bool = False


def generate(request: ImageRequest, *, store: Store, transport: Transport, daily_limit: int,
             approved: bool, free_only: bool, timeout: int, cancel: Event | None,
             _attempt: _Attempt | None = None) -> ImageResult:
    if type(request) is not ImageRequest:
        raise InvalidRequest("expected a typed image request")
    if approved is not True or free_only is not False:
        raise InvalidRequest("paid image generation requires explicit approval")
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise InvalidRequest("image timeout must be 1..120 seconds")
    if type(daily_limit) is not int or not 1 <= daily_limit <= 10000:
        raise BudgetExceeded("set an image daily limit of 1..10000")
    deadline = time.monotonic() + timeout

    def checkpoint():
        if cancel is not None and cancel.is_set():
            raise ImageCancelled("image generation cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ImageTimeout("image deadline exceeded")
        return remaining

    checkpoint()
    route = capabilities()
    key = os.getenv(route["auth_env"], "").strip()
    if not key:
        raise MissingCredential("missing image provider credential")
    body = {k: route[k] for k in ("model", "n", "quality", "size", "output_format")}
    body["prompt"] = request.prompt
    headers = credential_headers(get_provider("openai"), key)
    try:
        if _attempt is None:
            ticket = store.reserve(BUCKET, "local", daily_limit)
        else:
            identity = f"image.generate:{_attempt.project}:{_attempt.request_id}"
            _attempt.reserved = None  # interruption may race COMMIT
            try:
                ticket = store.reserve(BUCKET, _attempt.project, daily_limit, _attempt_id=identity)
                _attempt.reserved = True
            except (DuplicateAttempt, BudgetExceeded):
                _attempt.reserved = False
                raise
    except BudgetExceeded:
        raise BudgetExceeded("image daily limit reached") from None
    status = "failed"
    try:
        remaining = checkpoint()
        try:
            if _attempt is not None:
                timeout = min(timeout, remaining)
                _attempt.dispatched = True
                status = "unresolved"
            payload = transport.request_json("POST", route["endpoint"], headers=headers,
                                             body=body, timeout=timeout, max_bytes=12_000_000)
            result = _decode(payload)
            if _attempt is not None:
                _attempt.validated = True
        except TimeoutError:
            raise ImageTimeout("image request timed out") from None
        except UpstreamError:
            checkpoint()
            raise
        except Exception:
            checkpoint()
            raise ProviderUnavailable("image request failed or invalid PNG response") from None
        checkpoint()
        status = "success"
        return result
    except ImageCancelled:
        status = "cancelled"
        raise
    finally:
        store.finish(ticket, status)
