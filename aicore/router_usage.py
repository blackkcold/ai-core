"""Private OpenRouter Chat Completions observer. No response IDs or content retained."""
from decimal import Decimal
import json
import logging

from .billing import ShadowLedger
from .pricing import Route, check, count, unique


def _amount(value):
    if value is None:
        return None
    # Never round a float that has already lost the provider's numeric spelling.
    check(type(value) in (int, Decimal))
    number = Decimal(value)
    check(number.is_finite() and not number.is_signed())
    check(number.adjusted() < 12 and -32 <= number.as_tuple().exponent <= 12)
    return format(number, "f")


def _extract(raw):
    check(type(raw) is dict)
    check(raw.get("deferred_tools_details") is None)
    tokens = {"input": count(raw["prompt_tokens"]), "output": count(raw["completion_tokens"])}
    check(count(raw["total_tokens"]) == tokens["input"] + tokens["output"])
    for field, keys in (
        ("prompt_tokens_details", {"cached_tokens": "cache_read", "cache_write_tokens": "cache_write"}),
        ("completion_tokens_details", {"reasoning_tokens": "reasoning"}),
    ):
        detail = raw.get(field)
        if detail is not None:
            check(type(detail) is dict)
            for key, meter in keys.items():
                if detail.get(key) is not None:
                    tokens[meter] = count(detail[key])
    check(tokens.get("cache_read", 0) + tokens.get("cache_write", 0) <= tokens["input"])
    check(tokens.get("reasoning", 0) <= tokens["output"])
    byok = raw.get("is_byok")
    check(byok is None or type(byok) is bool)
    details = raw.get("cost_details")
    check(details is None or type(details) is dict)
    return tokens, {"is_byok": byok, "router_credits": _amount(raw.get("cost")),
                    "upstream_inference_cost": _amount((details or {}).get("upstream_inference_cost")),
                    "upstream_unit": None}


def begin(enabled, store, tenant, ticket, provider, model, region):
    if enabled is not True or provider != "openrouter" or not ticket:
        return None
    try:
        ledger = ShadowLedger(store)
        route = Route(provider, model, "observed", region=region or "global")
        if ledger.begin(tenant, ticket, route):
            return _Capture(ledger, tenant, ticket)
    except Exception:
        # Never log exception text or fail a reserved request on observation errors.
        logging.getLogger(__name__).warning("Shadow capture unavailable")
    return None


class _Capture:
    def __init__(self, ledger, tenant, event):
        self.ledger, self.tenant, self.event = ledger, tenant, event
        self.state = "missing"
        self.report = None
        self.done = False
        self.reasons = {}

    def receive(self, payload, *, stream=False):
        """Inspect raw numeric JSON independently of the public decoder."""
        try:
            if stream and payload == "[DONE]":
                self.done = True
                return
            if self.state != "missing":
                self.state = "ambiguous"
                return
            obj = payload if isinstance(payload, dict) else json.loads(
                payload, parse_float=Decimal, object_pairs_hook=unique)
            check(isinstance(obj, dict) and obj.get("error") is None)
            if stream:
                for choice in obj.get("choices") or []:
                    reason = choice.get("finish_reason")
                    index = count(choice.get("index", 0))
                    if reason is not None:
                        check(reason in ("stop", "length", "tool_calls", "function_call", "content_filter"))
                        check(self.reasons.get(index, reason) == reason)
                        self.reasons[index] = reason
            if obj.get("usage") is not None:
                if stream:
                    check(self.reasons and type(obj.get("choices")) is list)
                    for choice in obj["choices"]:
                        delta = choice.get("delta") or {}
                        check(choice.get("finish_reason") and not any(
                            value for key, value in delta.items() if key != "role"))
                self.report = _extract(obj["usage"])
                self.state = "observed"
        except Exception:
            self.state = "invalid"

    def finish(self, status, *, stream=False):
        try:
            if status != "success":
                state = status
            elif stream and not self.done:
                state = "incomplete"
            else:
                state = self.state
            tokens, costs = self.report if state == "observed" else (None, {})
            # An observed router charge is never a direct-model quote or USD invoice.
            outcome = {"terminal": status, "usage": tokens, "provider_reported_usd": None,
                       "estimate": {"status": "unknown", "amount": None, "reason": "router_observation"},
                       "authoritative": False,
                       "openrouter": {"version": 1, "state": state, **costs}}
            self.ledger._commit(self.tenant, self.event, outcome)
        except Exception:
            logging.getLogger(__name__).warning("Shadow event unresolved")
