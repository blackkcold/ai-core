"""Trusted host capability previews. Recipes describe constraints and confer no authority."""
from contextlib import closing
import os
import re
import sqlite3
import sys
from time import monotonic

from .budget import BASE, PROVIDER, UNIT, ProjectBudget, _DuplicateAttempt, amount, identifier
from .errors import BudgetExceeded, CoreError, InvalidRequest
from .free import local_is_unmetered
from .image_capsule import image, image_command, image_example, image_plan, image_proposal
from .profiles import _load_document
from .registry import get_provider
from .search_capsule import search, search_example, search_plan
from .settings import Settings
from .store import Store

_FIXED = {"version": "preview-1", "capability": "chat.private", "provider": PROVIDER,
          "privacy": "loopback", "budget": UNIT}


def example(model, max_output=64):
    recipe = {**_FIXED, "model": model, "max_output": max_output}
    plan(recipe)
    return recipe


def plan(recipe):
    """Inspect a recipe offline. Execution remains capability-specific."""
    if type(recipe) is dict and recipe.get("capability") == "image.generate":
        return image_plan(recipe)
    if type(recipe) is dict and recipe.get("capability") == "search.wikipedia":
        return search_plan(recipe)
    return _chat_plan(recipe)


def _chat_plan(recipe):
    """Validate a declaration offline. No model discovery or state access."""
    if type(recipe) is not dict or recipe.keys() != _FIXED.keys() | {"model", "max_output"}:
        raise InvalidRequest("unexpected or missing capsule fields")
    for field, value in _FIXED.items():
        if recipe[field] != value:
            raise InvalidRequest("unsupported capsule " + field)
    model = recipe["model"]
    if (type(model) is not str or not re.fullmatch(
            r"(?:[A-Za-z0-9][A-Za-z0-9_.-]{0,47}/)?[A-Za-z0-9][A-Za-z0-9_.-]{0,79}:[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", model)
            or not local_is_unmetered(PROVIDER, model)):
        raise InvalidRequest("expected a local Ollama model with an explicit tag")
    limit = recipe["max_output"]
    if type(limit) is not int or not 1 <= limit <= 8192:
        raise InvalidRequest("capsule max_output must be an integer from 1 to 8192")
    provider = get_provider(PROVIDER)
    if (provider.protocol != "ollama" or provider.auth != "none" or provider.endpoint() != BASE
            or provider.models_url != BASE + "/api/tags"):
        raise InvalidRequest("local adapter unavailable")
    return {"version": _FIXED["version"], "capability": _FIXED["capability"],
            "verified": ["schema", "registry_loopback", "output_limit"],
            "candidate": {"provider": PROVIDER, "model": model, "reason": "exact_local_only"},
            "excluded": {"auto": "no_fallback", "cloud": "loopback_only", "stream": "unsupported"},
            "availability": "unknown", "project_budget": "unchecked", "requests": 0,
            "requires": ["host_project", "matching_budget", "local_model_probe"],
            "unit": UNIT, "max_output": limit, "reserve_units": 1 + limit}


def load(path):
    recipe = _load_document(path)
    plan(recipe)
    return recipe


_BUNDLE = "bundle-preview-1"
_OPERATIONS = {"invoke": "chat.private", "search": "search.wikipedia", "image": "image.generate"}


def bundle_example(model=None):
    """Build a local declaration. No route or permission is enabled."""
    recipes = [search_example(), image_example()]
    if model is not None:
        recipes.insert(0, example(model))
    return {"version": _BUNDLE, "recipes": recipes}


def _index(document):
    if type(document) is dict and "recipes" in document:
        recipes = document["recipes"]
        if (document.keys() != {"version", "recipes"} or document["version"] != _BUNDLE
                or type(recipes) is not list or not 1 <= len(recipes) <= len(_OPERATIONS)):
            raise InvalidRequest("invalid capsule bundle")
    else:
        recipes = [document]
    index = {}
    for recipe in recipes:
        capability = plan(recipe)["capability"]
        if capability in index:
            raise InvalidRequest("duplicate capsule capability")
        index[capability] = recipe
    return index


def load_bundle(path):
    """Validate the entire local file once. Also accepts one preview-1 recipe."""
    return _index(_load_document(path))


class _Stopped(Exception):
    pass


class _Guard:
    def __init__(self, route, timeout, cancel):
        self.model = route["model"]
        self.cancel = cancel
        self.start = monotonic()
        self.end = self.start + timeout
        self.phase = "admission"
        self.reserved = False
        self.usage = None
        self.reason = None
        self.text_only = False

    def check(self):
        remaining = self.end - monotonic()
        if self.cancel is not None and self.cancel.is_set():
            raise _Stopped("cancelled")
        if remaining <= 0:
            raise _Stopped("deadline")
        return remaining

    def before(self, options, phase):
        options["timeout"] = min(options["timeout"], self.check())
        self.phase = phase

    def observe(self, data):
        self.usage = {"input": data["prompt_eval_count"], "output": data["eval_count"],
                      "source": "ollama_final"}
        self.reason = data.get("done_reason")
        self.text_only = (type(data["message"].get("content")) is str
                          and not data["message"].get("tool_calls")
                          and self.reason in (None, "stop", "length"))
        self.phase = "response"


def invoke(recipe, prompt, *, budget, request_id, timeout=60, cancel=None):
    """Trusted host binds a durable ProjectBudget and a stable opaque ID per intent."""
    selected = _chat_plan(recipe)
    if not isinstance(budget, ProjectBudget):
        raise InvalidRequest("bind a configured project budget")
    identifier(request_id)
    amount(timeout, 300)
    route = selected["candidate"]
    guard = _Guard(route, timeout, cancel)
    result = None
    state = "not_reserved"
    units = None
    status = "rejected"
    try:
        guard.check()
        response = budget._chat(request_id, prompt, max_output=selected["max_output"], guard=guard)
        state = "settled"
        units = 1 + guard.usage["output"]
        guard.check()
        message = response["choices"][0]["message"]
        if not guard.text_only:
            status = "unsupported_response"
        else:
            status = "partial" if guard.reason == "length" else "completed"
            result = message["content"]
    except _Stopped as exc:
        status = str(exc)
    except KeyboardInterrupt:
        status = "cancelled"
    except _DuplicateAttempt:
        status = "duplicate"
        state = "inspect_existing"
    except BudgetExceeded:
        status = "overrun" if guard.reserved else "budget_exceeded"
    except (CoreError, OSError, sqlite3.Error, ValueError, RecursionError):
        status = {"admission": "rejected", "discovery": "local_preflight_failed"}.get(
            guard.phase, "unresolved")
        try:
            guard.check()
        except _Stopped as exc:
            status = str(exc)
    if guard.reserved and state != "settled":
        state = "unknown"
        try:
            history = budget.status(request_id)["history"]
            last = history[-1]["op"]
            state = {"release": "released", "dispatch": "held", "overrun": "held",
                     "reserve": "held", "settle": "settled"}.get(last, "unknown")
            if state == "settled":
                units = history[-1]["used"]
        except (CoreError, sqlite3.Error, IndexError):
            pass
    sent = guard.phase in ("dispatch", "response")
    receipt = {"version": selected["version"], "capability": selected["capability"],
               "project": budget.project, "request_id": request_id, "timeout_seconds": timeout,
               "elapsed_ms": int((monotonic() - guard.start) * 1000),
               "attempts": int(sent), "phase": guard.phase, "status": status,
               "route": {"provider": PROVIDER, "model": guard.model} if sent else None,
               "route_evidence": "final_model" if guard.usage else "dispatch_intent" if sent else None,
               "usage": guard.usage, "price": None, "price_evidence": "unknown",
               "unit": UNIT, "unit_source": "project_budget", "budget_state": state,
               "reserved_units": selected["reserve_units"] if guard.reserved else None,
               "settled_units": units}
    hint = {
        "rejected": "check prompt and matching project model and output limit",
        "local_preflight_failed": "check the loopback daemon and exact installed local tag",
        "duplicate": "inspect the original budget attempt",
        "unresolved": "inspect the hold before any further action",
        "overrun": "stop traffic and review the project journal",
    }.get(status)
    if hint:
        receipt["hint"] = hint
    return {"receipt": receipt, "output": result}


def command(args):
    if args.operation == "image-example":
        return image_example()
    if args.operation == "search-example":
        return search_example(args.limit)
    if args.operation == "example":
        return example(args.model, args.max_output)
    if args.operation == "bundle-example":
        return bundle_example(args.model)
    document = _load_document(args.file)
    if args.operation in ("plan", "doctor"):
        if type(document) is dict and "recipes" in document:
            return {"version": _BUNDLE, "requests": 0,
                    "capabilities": {key: plan(value) for key, value in _index(document).items()}}
        return plan(document)
    recipe = _index(document).get(_OPERATIONS[args.operation])
    if recipe is None:
        raise InvalidRequest("requested capability is absent from this file")
    path = os.getenv("AI_CORE_STATE_DB", Settings().state_db)
    if not path.strip() or path == ":memory:":
        raise InvalidRequest("capsule requires durable local state")
    try:
        with closing(Store(path)) as store:
            if args.operation == "image":
                return image_command(args, recipe, store)
            if args.operation == "search":
                return search(recipe, sys.stdin.read(602), store=store, project=args.project,
                              request_id=args.request_id, allow_wikipedia=args.allow_wikipedia,
                              daily_limit=args.daily_limit, cache_seconds=args.cache_seconds,
                              settings=Settings.from_env())
            return invoke(recipe, sys.stdin.read(65537), budget=ProjectBudget(store, args.project),
                          request_id=args.request_id, timeout=args.timeout)
    except (OSError, sqlite3.Error, ValueError):
        raise InvalidRequest("check the local project database and input") from None
