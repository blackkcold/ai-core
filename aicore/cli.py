"""Command-line entrypoint: serve, mcp, providers, models, search, fetch and setup."""
from __future__ import annotations

import argparse
import json
import sys

from .errors import CoreError, InvalidRequest
from .generator import generate_setup
from .registry import list_providers
from .service import Service
from .settings import Settings
from .search import list_search_providers


def parser():
    p = argparse.ArgumentParser(prog="ai-core", description="Shared AI provider and search toolkit")
    sub = p.add_subparsers(dest="command", required=True)
    capsule = sub.add_parser("capsule", help="Plan or run a capability with explicit host policy")
    commands = capsule.add_subparsers(dest="operation", required=True)
    example = commands.add_parser("example", allow_abbrev=False)
    example.add_argument("--model", required=True)
    example.add_argument("--max-output", type=int, default=64)
    bundle = commands.add_parser("bundle-example", allow_abbrev=False,
                                 help="Declare search and image, plus private chat with --model")
    bundle.add_argument("--model", help="Exact local Ollama tag")
    commands.add_parser("image-example", allow_abbrev=False)
    picture = commands.add_parser("image", allow_abbrev=False)
    picture.add_argument("file")
    picture.add_argument("--project", required=True)
    picture.add_argument("--request-id", required=True)
    picture.add_argument("--provider", required=True)
    picture.add_argument("--model", required=True)
    picture.add_argument("--approve-paid", action="store_true", required=True)
    picture.add_argument("--reviewed-prompt-stdin", action="store_true", required=True)
    sample = commands.add_parser("search-example", allow_abbrev=False)
    sample.add_argument("--limit", type=int, default=5)
    public = commands.add_parser("search", allow_abbrev=False)
    public.add_argument("file")
    public.add_argument("--project", required=True)
    public.add_argument("--request-id", required=True)
    public.add_argument("--allow-wikipedia", action="store_true", required=True)
    public.add_argument("--daily-limit", type=int, required=True)
    public.add_argument("--cache-seconds", type=int, default=0)
    public.add_argument("--query-stdin", action="store_true", required=True)
    for op in ("plan", "doctor", "invoke"):
        cmd = commands.add_parser(op, allow_abbrev=False)
        cmd.add_argument("file")
        if op == "invoke":
            cmd.add_argument("--project", required=True)
            cmd.add_argument("--request-id", required=True)
            cmd.add_argument("--timeout", type=int, default=60)
            cmd.add_argument("--prompt-stdin", action="store_true", required=True)
    budget = sub.add_parser("budget", help="Explicit local virtual project units")
    actions = budget.add_subparsers(dest="operation", required=True)
    for op in ("configure", "raise-limit", "status", "audit", "rebuild", "chat", "release", "settle", "reverse"):
        cmd = actions.add_parser(op, allow_abbrev=False)
        cmd.add_argument("--project", required=True)
        if op in ("configure", "raise-limit"):
            cmd.add_argument("--ceiling", type=int, required=True)
        elif op not in ("audit", "rebuild"):
            cmd.add_argument("--attempt", required=op != "status")
        if op in ("configure", "chat"):
            cmd.add_argument("--max-output", type=int, required=True)
        if op == "configure":
            cmd.add_argument("--model", required=True)
        if op == "chat":
            cmd.add_argument("--prompt-stdin", action="store_true", required=True)
        if op == "raise-limit":
            cmd.add_argument("--previous", type=int, required=True)
        if op in ("release", "settle", "reverse", "rebuild"):
            cmd.add_argument("--confirmed", action="store_true", required=True)
        if op == "settle":
            cmd.add_argument("--units", type=int, required=True)
    from .pricing import UNITS
    pricing = sub.add_parser("pricing", help="Offline quotes and explicit public candidate refresh")
    price = pricing.add_subparsers(dest="operation", required=True)
    price.add_parser("list", help="Reviewed rates, including expired entries")
    price.add_parser("refresh", help="Attempt one public OpenRouter text metadata GET if due")
    price.add_parser("catalog", help="Inspect selected offline price candidates")
    price.add_parser("candidates", help="Show unreviewed local observations")
    quote = price.add_parser("quote", help="Estimate a fully specified usage breakdown")
    for field in ("provider", "model", "tier"):
        quote.add_argument("--" + field, required=True)
    for field, default in (("capability", "chat"), ("region", "global"), ("currency", "USD")):
        quote.add_argument("--" + field, default=default)
    for field in UNITS:
        quote.add_argument("--" + field.replace("_", "-"), type=int)
    billing = sub.add_parser("billing", help="Local shadow ledger, no charges")
    usage = billing.add_subparsers(dest="operation", required=True).add_parser("usage")
    usage.add_argument("--tenant", required=True)
    sub.add_parser("serve", help="Start local HTTP gateway")
    sub.add_parser("mcp", help="Run JSON-RPC MCP stdio server")
    sub.add_parser("providers", help="List LLM providers")
    sub.add_parser("search-providers", help="List search adapters")
    models = sub.add_parser("models", help="Discover live provider models")
    models.add_argument("--provider", default="auto")
    models.add_argument("--refresh", action="store_true")
    reference = sub.add_parser("model-reference", help="Opt-in Models.dev reference prices and capabilities")
    reference.add_argument("--provider", required=True)
    reference.add_argument("--refresh", action="store_true")
    search = sub.add_parser("search", help="Run an explicitly budgeted web search")
    search.add_argument("query")
    search.add_argument("--provider")
    search.add_argument("--limit", type=int, default=6)
    search.add_argument("--recency")
    search.add_argument("--mode", choices=["free-first", "deep"], default="free-first")
    fetch = sub.add_parser("fetch", help="Read a public HTTPS page")
    fetch.add_argument("url")
    setup = sub.add_parser("setup", help="Generate connection example")
    setup.add_argument("--provider", required=True)
    setup.add_argument("--language", choices=["python", "typescript", "swift", "kotlin", "curl"], default="python")
    setup.add_argument("--model", default="REPLACE_WITH_MODEL_ID")
    setup.add_argument("--mode", choices=["core", "native"], default="core")
    chat = sub.add_parser("chat", help="Send one model request (requires explicit daily budget)")
    chat.add_argument("--provider", default="auto")
    chat.add_argument("--model", default="auto")
    chat.add_argument("--reasoning-effort", default="auto",
                      choices=["auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"])
    chat.add_argument("--session-id", help="Opaque ID reused for the same conversation; omit for a one-shot Command Code request")
    prompt_group = chat.add_mutually_exclusive_group(required=True)
    prompt_group.add_argument("--prompt")
    prompt_group.add_argument("--prompt-stdin", action="store_true",
                              help="Read prompt text from stdin to keep it out of shell history")
    free = sub.add_parser("free-models", help="Discover local models or inspect bundled access evidence")
    free.add_argument("--offline", action="store_true", help="Read reviewed access conditions without probing runtimes")
    free.add_argument("--provider", help="Filter offline evidence by provider ID (implies --offline)")
    free.add_argument("--doctor", action="store_true", help="Check evidence age and credential presence offline")
    bootstrap = sub.add_parser("setup-free", help="Download a small free model using installed Ollama (explicit opt-in)")
    bootstrap.add_argument("--model", default="qwen3:0.6b")
    image = sub.add_parser("image", help="Opt-in metered image generation")
    actions = image.add_subparsers(dest="operation", required=True)
    actions.add_parser("capabilities", help="Offline image adapter details")
    generate = actions.add_parser("generate", help="Read a prompt from stdin and create a new PNG here")
    generate.add_argument("--provider", required=True)
    generate.add_argument("--model", required=True)
    generate.add_argument("--approve-paid", action="store_true",
                          help="Authorize this one metered request")
    profile = sub.add_parser("profile", help="Use a trusted local chat profile")
    operations = profile.add_subparsers(dest="operation", required=True)
    operations.add_parser("example", help="Print a disabled JSON example")
    for op in ("validate", "doctor", "chat"):
        command = operations.add_parser(op)
        command.add_argument("file")
        if op == "chat":
            prompts = command.add_mutually_exclusive_group(required=True)
            prompts.add_argument("--prompt")
            prompts.add_argument("--prompt-stdin", action="store_true")
    sub.add_parser("usage", help="Display local request and model usage")
    return p


def _budget(args):
    import os
    import sqlite3
    from contextlib import closing
    from .budget import ProjectBudget
    from .store import Store

    path = os.getenv("AI_CORE_STATE_DB", Settings().state_db)
    if not path.strip() or path == ":memory:":
        raise InvalidRequest("virtual budgets require durable local state")
    try:
        with closing(Store(path)) as store:
            budget = ProjectBudget(store, args.project)
            if args.operation in ("audit", "rebuild"):
                return budget.audit(rebuild=args.operation == "rebuild")
            if args.operation == "configure":
                budget.configure(args.model, args.ceiling, args.max_output)
            elif args.operation == "raise-limit":
                budget.raise_limit(args.previous, args.ceiling)
            elif args.operation == "chat":
                return budget.chat(args.attempt, sys.stdin.read(65537), max_output=args.max_output)
            elif args.operation != "status":
                budget.reconcile(args.attempt, args.operation, units=getattr(args, "units", None))
            return budget.status(getattr(args, "attempt", None))
    except (sqlite3.Error, OSError, ValueError):
        raise InvalidRequest("check local budget state and attempt history") from None


def _pricing(args):
    import os
    import sqlite3
    from datetime import datetime, timezone
    from .pricing import UNITS, Route, pricebook, quote
    from .billing import read_usage
    from .price_discovery import candidates, refresh
    from .store import Store

    if args.operation == "catalog":
        from .price_candidates import catalog
        return catalog()
    if args.operation == "list":
        return {**pricebook(), "units_per_rate": UNITS, "authoritative": False,
                "as_of": datetime.now(timezone.utc).date().isoformat()}
    if args.operation == "quote":
        route = Route(args.provider, args.model, args.tier, args.capability, args.region, args.currency)
        return quote(route, {k: getattr(args, k) for k in UNITS if getattr(args, k) is not None})
    path = os.getenv("AI_CORE_STATE_DB", Settings().state_db)
    if not path.strip() or path == ":memory:":
        raise InvalidRequest("use persistent state for this command")
    try:
        if args.operation == "usage":
            return {"tenant": args.tenant, "latest_100": read_usage(path, args.tenant),
                    "scope": "explicit shadow events only"}
        store = Store(path)
        try:
            if args.operation == "refresh":
                return refresh(store)
            return candidates(store) or {"status": "empty", "requests": 0}
        finally:
            store.close()
    except (OSError, sqlite3.Error):
        raise InvalidRequest("cannot access local pricing state") from None


def _image(args):
    import os
    from pathlib import Path
    import sqlite3
    import tempfile

    from .runtime import Core
    from .images import ImageRequest

    if args.operation == "capabilities":
        return Core.image_capabilities()
    if not args.approve_paid:
        raise InvalidRequest("image generation requires --approve-paid")
    try:
        settings = Settings.from_env()
        if not settings.state_db.strip() or settings.state_db == ":memory:":
            raise InvalidRequest("image CLI requires persistent state")
        limit = int(os.getenv("AI_CORE_IMAGE_DAILY_LIMIT", "0"))
        request = ImageRequest(args.provider, args.model, sys.stdin.read(4001))
        with Core(settings, image_daily_limit=limit) as core:
            result = core.generate_image(request, approved=True, free_only=False)
        with tempfile.NamedTemporaryFile(dir=".", prefix="image-", suffix=".png", delete=False) as target:
            target.write(result.png)
        return {"file": Path(target.name).name, "mime": result.mime, "bytes": len(result.png),
                "provider": result.provider, "model": result.model}
    except (ValueError, OSError, sqlite3.Error):
        raise InvalidRequest("check image configuration, state and output directory") from None


def _profile(args):
    from . import profiles
    from .store import Store

    if args.operation == "example":
        return {"version": 1, "id": "local-demo", "provider": "lm-studio-local",
                "model": "replace-with-installed-id", "region": "local",
                "enabled": False, "free_only": True, "daily_limit": 5}
    raw = profiles.load_profile(args.file)
    if args.operation == "validate":
        return profiles.validate(raw)
    settings = Settings.from_env()
    if not settings.state_db.strip() or settings.state_db == ":memory:":
        raise InvalidRequest("profile CLI requires a persistent AI_CORE_STATE_DB")
    store = Store(settings.state_db)
    try:
        if args.operation == "doctor":
            return profiles.doctor(raw, settings, store)
        prompt = sys.stdin.read(262145) if args.prompt_stdin else args.prompt
        return profiles.chat(raw, prompt, settings, store)
    finally:
        store.close()


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "capsule":
            from .capsule import command
            result = command(args)
            print(json.dumps(result, indent=2))
            return 2 if args.operation in ("invoke", "search", "image") and result["receipt"]["status"] != "completed" else 0
        if args.command == "budget":
            print(json.dumps(_budget(args), indent=2))
            return 0
        if args.command in ("pricing", "billing"):
            result = _pricing(args)
            print(json.dumps(result, indent=2))
            return 2 if result.get("status") in ("rejected", "unknown", "superseded") else 0
        if args.command == "free-models" and (args.offline or args.doctor or args.provider is not None):
            from .access import access_catalog
            print(json.dumps(access_catalog(args.provider, doctor=args.doctor), indent=2))
            return 0
        if args.command == "image":
            print(json.dumps(_image(args)))
            return 0
        if args.command == "profile":
            import sqlite3
            try:
                value = _profile(args)
            except (ValueError, OSError, sqlite3.Error):
                raise InvalidRequest("invalid profile environment or state database") from None
            print(json.dumps(value, ensure_ascii=True, indent=2))
            return 2 if args.operation == "doctor" and not value["ready"] else 0
        if args.command == "providers":
            value = {"providers": [x.public() for x in list_providers()]}
        elif args.command == "search-providers":
            value = {"providers": list_search_providers()}
        elif args.command == "setup":
            value = generate_setup(args.provider, language=args.language,
                                   model=args.model, mode=args.mode)
        elif args.command == "mcp":
            from .mcp import main as mcp_main
            mcp_main()
            return 0
        elif args.command == "setup-free":
            import re
            import shutil
            import subprocess
            if not re.fullmatch(r"[A-Za-z0-9_.:/+-]{1,180}", args.model):
                raise ValueError("invalid local model ID")
            if not shutil.which("ollama"):
                raise ValueError("Ollama is not installed; visit https://ollama.com/download")
            return subprocess.run(["ollama", "pull", args.model], check=False).returncode
        else:
            service = Service(Settings.from_env())
            if args.command == "serve":
                service.run()
                return 0
            try:
                if args.command == "models":
                    value = service.models.list(args.provider, refresh=args.refresh)
                elif args.command == "model-reference":
                    value = service.reference.list(args.provider, refresh=args.refresh)
                elif args.command == "search":
                    value = service.search.search({"query": args.query, "limit": args.limit,
                        "recency": args.recency, "provider": args.provider, "mode": args.mode})
                elif args.command == "fetch":
                    value = service.fetcher(args.url)
                elif args.command == "chat":
                    prompt = args.prompt
                    if args.prompt_stdin:
                        prompt = sys.stdin.read(262145)
                        if len(prompt.encode("utf-8")) > 256_000:
                            raise ValueError("prompt from stdin exceeds 256 kB")
                    request = {"provider": args.provider, "model": args.model,
                               "messages": [{"role": "user", "content": prompt}],
                               "reasoning_effort": args.reasoning_effort}
                    if args.session_id is not None:
                        request["session_id"] = args.session_id
                    value = service.chat.chat(request)
                elif args.command == "free-models":
                    from .free import free_catalog
                    value = free_catalog(service.chat.transport)
                elif args.command == "usage":
                    value = {"search": service.store.usage(), "llm": service.store.llm_usage()}
                else:
                    raise ValueError("unknown command")
            finally:
                service.store.close()
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    except (CoreError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
