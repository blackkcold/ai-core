"""Trusted image review and at-most-once local admission for a stable intent."""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

from . import images
from .budget import identifier
from .errors import BudgetExceeded, InvalidRequest, MissingCredential, ProviderUnavailable, UpstreamError
from .store import DuplicateAttempt, Store
from .transport import Transport


def image_example():
    return {"version": "preview-1", "capability": "image.generate", "privacy": "reviewed-text",
            "provider": "openai", "model": images.MODEL, "budget": "image-request"}


def image_plan(recipe):
    route = images.capabilities()
    if (type(recipe) is not dict or recipe != image_example() or route["cost"] != "metered"
            or route["provider"] != "openai" or route["model"] != images.MODEL
            or route["endpoint"] != "https://api.openai.com/v1/images/generations"
            or route["auth_env"] != "OPENAI_API_KEY"):
        raise InvalidRequest("expected the reviewed metered image recipe")
    return {**recipe, "requests": 0, "max_requests": 1, "unit": recipe["budget"], "reserve_units": 1,
            "candidate": route, "verified": ["schema", "fixed_image_adapter"],
            "requires": ["reviewed_text", "paid_approval", "image_daily_limit", "durable_store", "credential"],
            "availability": "unknown", "project_budget": "unchecked", "price": None}


def image_proposal(recipe, reply):
    """Extract one inert request from a final, normalized chat response."""
    image_plan(recipe)
    choices = reply.get("choices") if type(reply) is dict else None
    if (type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict
            or reply.get("object") != "chat.completion" or "delta" in choices[0]
            or choices[0].get("finish_reason") != "tool_calls"):
        raise InvalidRequest("expected one terminal tool choice")
    msg = choices[0].get("message")
    calls = msg.get("tool_calls") if type(msg) is dict else None
    if (type(calls) is not list or len(calls) != 1 or msg.get("role") != "assistant"
            or msg.get("refusal") or "function_call" in msg):
        raise InvalidRequest("expected one assistant image proposal")
    request = images.ImageRequest.from_tool(calls[0], provider="openai", model=images.MODEL)
    # Reject terminal controls and bidi overrides that can disguise text at review.
    if any((ord(c) < 32 and c not in "\n\t") or 127 <= ord(c) <= 159
           or 0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in request.prompt):
        raise InvalidRequest("unsafe image proposal display characters")
    return request


def image(recipe, request, *, store, project, request_id, confirm_paid=None,
          free_only=True, daily_limit=0, timeout=120, cancel=None):
    """Only a trusted host can approve the exact text, route and independent count limit."""
    plan = image_plan(recipe)
    identifier(project)
    identifier(request_id)
    if type(request) is not images.ImageRequest or not isinstance(store, Store) or store.path == ":memory:":
        raise InvalidRequest("bind a reviewed image request and a durable store")
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise InvalidRequest("image timeout must be 1..120 seconds")
    # Snapshot once. Never consult a mutable chat response after review.
    approved_text = images.ImageRequest(request.provider, request.model, request.prompt)
    attempt = images._Attempt(project, request_id)
    start = time.monotonic()
    output = None
    status = "rejected"
    try:
        if cancel is not None and cancel.is_set():
            status = "cancelled"
        elif type(daily_limit) is not int or not 1 <= daily_limit <= 10000:
            status = "budget_disabled"
        elif free_only is False and callable(confirm_paid):
            review = {**plan, "project": project, "request_id": request_id, "daily_limit": daily_limit}
            try:
                confirmed = confirm_paid(approved_text, review)
            except Exception:
                # Callback exceptions can contain the proposed text.
                confirmed = False
                status = "review_failed"
            if confirmed is True:
                output = images.generate(approved_text, store=store, transport=Transport(use_proxy=False),
                                         daily_limit=daily_limit, approved=True, free_only=False,
                                         timeout=timeout, cancel=cancel, _attempt=attempt)
                status = "completed"
    except DuplicateAttempt:
        status = "duplicate"
    except BudgetExceeded:
        status = "budget_exceeded"
    except MissingCredential:
        status = "missing_credential"
    except (KeyboardInterrupt, images.ImageCancelled):
        status = "cancelled"
    except images.ImageTimeout:
        status = "deadline"
    except (ProviderUnavailable, UpstreamError, sqlite3.Error, OSError):
        status = "unresolved" if attempt.dispatched else "unavailable"
    units = None if attempt.reserved is None else int(attempt.reserved)
    sent = attempt.dispatched
    receipt = {"version": plan["version"], "capability": plan["capability"], "project": project,
               "request_id": request_id, "status": status, "attempts": units, "requests": int(sent),
               "phase": "response" if attempt.validated else "dispatch" if sent else "admission",
               "route": {"provider": request.provider, "model": request.model} if sent else None,
               "route_evidence": "requested" if sent else None,
               "delivery": "validated_png" if attempt.validated else "unknown" if sent else "not_sent",
               "unit": plan["unit"], "reserved_units": units,
               "budget_state": "unknown" if units is None else "counted" if units else "not_reserved",
               "price": None, "price_evidence": "unknown", "timeout_seconds": timeout,
               "elapsed_ms": int((time.monotonic() - start) * 1000)}
    return {"receipt": receipt, "output": output if status == "completed" else None}


def image_command(args, recipe, store):
    """CLI accepts only separately reviewed text and writes an exclusive random file."""
    try:
        limit = int(os.getenv("AI_CORE_IMAGE_DAILY_LIMIT", "0"))
    except ValueError:
        raise InvalidRequest("invalid image daily limit") from None
    request = images.ImageRequest(args.provider, args.model, sys.stdin.read(4001))
    value = image(recipe, request, store=store, project=args.project, request_id=args.request_id,
                  daily_limit=limit, free_only=False, confirm_paid=lambda *_: args.approve_paid)
    result = value["output"]
    if result is not None:
        value["output"] = None
        path = None
        try:
            with tempfile.NamedTemporaryFile(dir=".", prefix="image-", suffix=".png", delete=False) as f:
                path = Path(f.name)
                f.write(result.png)
            value["output"] = {"file": path.name, "mime": result.mime, "bytes": len(result.png)}
        except (OSError, KeyboardInterrupt):
            value["receipt"]["status"] = "output_failed"
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
    return value
