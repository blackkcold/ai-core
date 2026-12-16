"""C0 search contract fixtures and a deterministic H1/H2 fixture consumer.

This test reads only files inside this repository under ``contracts/search``.
It never reads another working tree, starts a service, calls the network or
claims that fixture replay proves live provider/model quality or host UI
integration. The fixture consumer implements the contract semantics over the
shared fictional cases; it is not the production runner and not a live
integration test.
"""
import hashlib
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts" / "search"
VERSIONS = (1, 2)
FILES = ("request.schema.json", "event.schema.json", "cases.jsonl")

# Pinned SHA-256 of the exact fixtures copied into NewsBar's test bundle.
PINNED_SHA256 = {
    (1, "request.schema.json"): "8cb43bb18e2fda208a51ce38936d05e20406da1c0b5c51cadcbda517faa68637",
    (1, "event.schema.json"): "439ccc54be3dcb775b5c34193aa8bf26a769f21ee86213a77e8c84ce89bf289f",
    (1, "cases.jsonl"): "d081739d284ab8596b55349298325bb4bec905b6284f05fc7182a3ec57ad08f1",
    (2, "request.schema.json"): "060cfeadf8f2475de60c75c176395f282f63a0b38d9d38be7eb2f142a5e92e0a",
    (2, "event.schema.json"): "080dc6afe5a8faaf16f7ce4b3d31beee07343916156ae5bbd893657f53db269d",
    (2, "cases.jsonl"): "717bfc715c32ecaead620b01cbd06e3610e0534077fa84acd0fce7f1e32b7817",
}

BUDGET_CEILINGS = {
    "maxVariants": 3,
    "maxProvidersPerVariant": 2,
    "maxSearches": 6,
    "maxCandidates": 24,
    "maxReadDispatches": 5,
    "maxSuccessfulPages": 3,
    "maxConcurrentReads": 2,
    "maxModelDispatches": 2,
    "dailySearchLimit": 20,
    "maxVisibleCharactersPerPage": 3000,
    "maxDistinctVisibleCharacters": 9000,
    "maxReadCharactersPerPage": 6000,
    "maxToolOperations": 3,
    "maxToolBatchBytes": 2048,
    "maxToolJSONDepth": 5,
    "maxModelReplyBytes": 16384,
    "maxVerifiedUnits": 2,
    "maxEvents": 64,
    "timeLimitSeconds": 15,
    "finalReserveSeconds": 6,
}
USAGE_KEYS = (
    "searches", "reads", "successfulPages", "models",
    "tools", "variants", "candidates", "dailyDispatches",
)
USAGE_TO_BUDGET = (
    ("searches", "maxSearches"),
    ("reads", "maxReadDispatches"),
    ("successfulPages", "maxSuccessfulPages"),
    ("models", "maxModelDispatches"),
    ("tools", "maxToolOperations"),
    ("variants", "maxVariants"),
    ("candidates", "maxCandidates"),
    ("dailyDispatches", "dailySearchLimit"),
)
FRAME_LIMIT_BYTES = 16384
REQUIRED_ENVELOPE = ["version", "runID", "seq", "revision", "kind", "payload"]
H1_KINDS = ["stage", "candidatePatch", "evidenceReplaced", "complete", "ended"]
H2_KINDS = ["stage", "candidatePatch", "evidenceReplaced", "evidenceFrozen",
            "verifiedUnit", "complete", "ended"]
STAGES = ["checking", "reading", "generating", "supplementing", "verifying"]
CAPABILITY_KEYS = ["listOnly", "answerOnly", "jsonBatch", "nativeBatch",
                   "canStreamText", "canResumeTools", "canStreamToolArgs",
                   "canSealUnits"]


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_cases(version):
    path = CONTRACTS / f"v{version}" / "cases.jsonl"
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(json.loads(line))
    return cases


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def zero_tickets():
    return {key: 0 for key in USAGE_KEYS}


def _is_int(value):
    return type(value) is int


def _is_number(value):
    return type(value) in (int, float)


def _is_type(value, name):
    if name == "object":
        return type(value) is dict
    if name == "array":
        return type(value) is list
    if name == "string":
        return type(value) is str
    if name == "boolean":
        return type(value) is bool
    if name == "integer":
        return _is_int(value)
    if name == "number":
        return _is_number(value)
    if name == "null":
        return value is None
    return False


def _resolve_ref(root, ref):
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref}")
    node = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def schema_valid(instance, schema, root=None):
    """Small JSON-Schema subset shared with the Swift contract test.

    Supports the keywords used by the checked-in v1/v2 schemas only. It is a
    deliberate fixture validator, not a general-purpose JSON Schema engine.
    """
    if root is None:
        root = schema
    if schema is True or schema == {}:
        return True
    if schema is False:
        return False
    if "$ref" in schema:
        return schema_valid(instance, _resolve_ref(root, schema["$ref"]), root)
    if "type" in schema:
        names = schema["type"]
        if type(names) is str:
            names = [names]
        if not any(_is_type(instance, name) for name in names):
            return False
    if "const" in schema:
        if canonical(instance) != canonical(schema["const"]):
            return False
    if "enum" in schema:
        if not any(canonical(instance) == canonical(item) for item in schema["enum"]):
            return False
    if _is_number(instance):
        if "minimum" in schema and instance < schema["minimum"]:
            return False
        if "maximum" in schema and instance > schema["maximum"]:
            return False
    if type(instance) is str:
        if "minLength" in schema and len(instance) < schema["minLength"]:
            return False
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            return False
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            return False
    if type(instance) is list:
        if "minItems" in schema and len(instance) < schema["minItems"]:
            return False
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            return False
        if schema.get("uniqueItems") and len({canonical(v) for v in instance}) != len(instance):
            return False
        if "items" in schema:
            if not all(schema_valid(item, schema["items"], root) for item in instance):
                return False
    if type(instance) is dict:
        for key in schema.get("required", []):
            if key not in instance:
                return False
        properties = schema.get("properties", {})
        for key, sub in properties.items():
            if key in instance and not schema_valid(instance[key], sub, root):
                return False
        additional = schema.get("additionalProperties", True)
        extra = [key for key in instance if key not in properties]
        if additional is False and extra:
            return False
        if type(additional) is dict:
            if not all(schema_valid(instance[key], additional, root) for key in extra):
                return False
    for sub in schema.get("allOf", []):
        if not schema_valid(instance, sub, root):
            return False
    if "anyOf" in schema:
        if not any(schema_valid(instance, sub, root) for sub in schema["anyOf"]):
            return False
    if "oneOf" in schema:
        if sum(1 for sub in schema["oneOf"] if schema_valid(instance, sub, root)) != 1:
            return False
    if "not" in schema:
        if schema_valid(instance, schema["not"], root):
            return False
    if "if" in schema:
        if schema_valid(instance, schema["if"], root):
            if "then" in schema and not schema_valid(instance, schema["then"], root):
                return False
        elif "else" in schema and not schema_valid(instance, schema["else"], root):
            return False
    return True


def validate_request(request, version, schema):
    if type(request) is not dict:
        return "request.schema"
    if not _is_int(request.get("version")):
        return "request.schema"
    if request["version"] != version:
        return "request.version.unsupported"
    budgets = request.get("budgets")
    if type(budgets) is dict:
        for field, ceiling in BUDGET_CEILINGS.items():
            value = budgets.get(field)
            if _is_number(value) and value > ceiling:
                return "request.budget.exceedsCeiling"
    if version == 1:
        caps = request.get("capabilities")
        if request.get("allowsOnlineTools") is True:
            return "request.protocolSwitch"
        if type(caps) is dict and caps.get("canSealUnits") is True:
            return "request.protocolSwitch"
    if not schema_valid(request, schema, schema):
        return "request.schema"
    if _is_number(budgets.get("finalReserveSeconds")) and _is_number(budgets.get("timeLimitSeconds")):
        if budgets["finalReserveSeconds"] > budgets["timeLimitSeconds"]:
            return "request.schema"
    return None


class Fail(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class BudgetStop(Exception):
    def __init__(self, code, usage):
        super().__init__(code)
        self.code = code
        self.usage = usage


def usage_error(usage, budgets):
    for usage_field, budget_field in USAGE_TO_BUDGET:
        if usage[usage_field] > budgets[budget_field]:
            return "budget." + budget_field
    return None


def validate_evidence_view(view, revision, old_view, budgets):
    if view.get("revision") != revision:
        return "event.revision"
    sources = view["sources"]
    spans = view["spans"]
    last_index = 0
    seen_source_ids = set()
    source_indexes = set()
    for source in sources:
        index = source["index"]
        source_id = source["id"]
        if index <= last_index or source_id in seen_source_ids:
            return "evidence.mutation"
        last_index = index
        seen_source_ids.add(source_id)
        source_indexes.add(index)
    refs = set()
    per_source = {}
    for span in spans:
        source_index = span["sourceIndex"]
        ref = span["ref"]
        if source_index not in source_indexes:
            return "evidence.missingSource"
        if ref in refs:
            return "evidence.mutation"
        refs.add(ref)
        per_source[source_index] = per_source.get(source_index, 0) + len(span["text"])
    if old_view is not None:
        old_sources = old_view["sources"]
        old_spans = old_view["spans"]
        if len(sources) < len(old_sources) or len(spans) < len(old_spans):
            return "evidence.mutation"
        for index, old in enumerate(old_sources):
            if canonical(sources[index]) != canonical(old):
                return "evidence.mutation"
        for index, old in enumerate(old_spans):
            if canonical(spans[index]) != canonical(old):
                return "evidence.mutation"
    max_per_page = budgets["maxVisibleCharactersPerPage"]
    max_total = budgets["maxDistinctVisibleCharacters"]
    if any(count > max_per_page for count in per_source.values()):
        return "evidence.budget"
    total_characters = sum(len(span["text"]) for span in spans)
    distinct_characters = sum(len(text) for text in {span["text"] for span in spans})
    if total_characters > max_total or distinct_characters > max_total:
        return "evidence.budget"
    return None


def evaluate_case(case, version, request_schema, event_schema):
    request = case["request"]
    events = case["events"]
    result = {
        "terminal": "protocolError",
        "error": None,
        "display": [],
        "retryableView": None,
        "tickets": zero_tickets(),
        "dropped": 0,
    }
    request_error = validate_request(request, version, request_schema)
    if request_error is not None:
        result["terminal"] = "requestRejected"
        result["error"] = request_error
        return result

    budgets = request["budgets"]
    run_id = request["runID"]
    allowed_kinds = H1_KINDS if version == 1 else H2_KINDS
    max_revision = 1 if version == 1 else 2
    revoke_after = case.get("revokeAfterSeq")
    tickets = zero_tickets()
    current_revision = 0
    current_view = None
    frozen = False
    verified_units = []
    completed = False
    display = []
    retry_view = None
    terminal = None
    error = None
    candidates = {}
    seen = {}
    next_seq = 1
    dropped = 0

    def fail(code):
        raise Fail(code)

    try:
        for event in events:
            if terminal is not None:
                dropped += 1
                continue
            if len(canonical(event).encode("utf-8")) > FRAME_LIMIT_BYTES:
                fail("frame.tooLarge")
            if type(event) is not dict:
                fail("event.schema")
            event_version = event.get("version")
            if not _is_int(event_version):
                fail("event.schema")
            if event_version != version:
                fail("event.version.unsupported")
            kind = event.get("kind")
            if type(kind) is str and kind not in allowed_kinds:
                fail("event.unknownKind")
            if not schema_valid(event, event_schema, event_schema):
                fail("event.schema")
            if event["runID"] != run_id:
                fail("event.runID")
            seq = event["seq"]
            frame = canonical(event)
            if seq in seen and seen[seq] == frame:
                dropped += 1
                continue
            if seq != next_seq:
                if seq in seen:
                    fail("event.seq.conflict")
                fail("event.seq.gap")
            revision = event["revision"]
            payload = event["payload"]

            if completed:
                if kind == "complete":
                    fail("complete.duplicate")
                if kind != "ended":
                    fail("event.afterComplete")

            if kind == "stage":
                if revision != current_revision:
                    fail("event.revision")
            elif kind == "candidatePatch":
                if revision != current_revision:
                    fail("event.revision")
                if version == 2:
                    if frozen:
                        fail("candidate.frozen")
                elif current_revision != 0:
                    fail("candidate.afterEvidence")
                for candidate in payload["candidates"]:
                    candidate_id = candidate["id"]
                    if candidate_id in candidates:
                        if canonical(candidates[candidate_id]) != canonical(candidate):
                            fail("candidate.mutation")
                    else:
                        candidates[candidate_id] = candidate
                        if len(candidates) > budgets["maxCandidates"]:
                            fail("budget.maxCandidates")
            elif kind == "evidenceReplaced":
                if version == 2 and frozen:
                    fail("evidence.frozen")
                if revision != current_revision + 1 or revision > max_revision:
                    fail("evidence.revision")
                view_error = validate_evidence_view(
                    payload["view"], revision, current_view, budgets
                )
                if view_error is not None:
                    fail(view_error)
                current_revision = revision
                current_view = payload["view"]
                if version == 1:
                    retry_view = "V1"
            elif kind == "evidenceFrozen":
                if frozen:
                    fail("evidence.frozen")
                if revision != current_revision:
                    fail("event.revision")
                if current_revision == 0 or current_view is None:
                    fail("evidence.empty")
                if "revision" in payload and payload["revision"] != revision:
                    fail("event.revision")
                frozen = True
                retry_view = f"V{current_revision}"
            elif kind == "verifiedUnit":
                if not frozen:
                    fail("publish.beforeFreeze")
                if revision != current_revision:
                    fail("event.revision")
                ref = payload["ref"]
                text = payload["text"]
                span = next((s for s in current_view["spans"] if s["ref"] == ref), None)
                if span is None:
                    fail("publish.unknownRef")
                if span["text"] != text:
                    fail("publish.text")
                if any(unit["ref"] == ref for unit in verified_units):
                    fail("publish.units")
                if len(verified_units) + 1 > min(2, budgets["maxVerifiedUnits"]):
                    fail("publish.units")
                verified_units.append({"ref": ref, "text": text})
                display = [dict(unit) for unit in verified_units]
            elif kind == "complete":
                if version == 1:
                    if current_revision == 0:
                        fail("publish.beforeEvidence")
                    if revision != current_revision:
                        fail("event.revision")
                else:
                    if not frozen:
                        fail("publish.beforeFreeze")
                    if revision != current_revision:
                        fail("event.revision")
                units = payload["units"]
                max_units = min(2, budgets["maxVerifiedUnits"])
                if not 1 <= len(units) <= max_units:
                    fail("publish.units")
                seen_refs = set()
                for unit in units:
                    ref = unit["ref"]
                    span = next((s for s in current_view["spans"] if s["ref"] == ref), None)
                    if span is None:
                        fail("publish.unknownRef")
                    if span["text"] != unit["text"]:
                        fail("publish.text")
                    if ref in seen_refs:
                        fail("publish.units")
                    seen_refs.add(ref)
                if version == 2:
                    if len(units) < len(verified_units) or any(
                        canonical(units[index]) != canonical(verified_units[index])
                        for index in range(len(verified_units))
                    ):
                        fail("publish.prefix")
                if "displayText" in payload:
                    if payload["displayText"] != "".join(unit["text"] for unit in units):
                        fail("publish.display")
                display = [{"ref": unit["ref"], "text": unit["text"]} for unit in units]
                completed = True
            elif kind == "ended":
                if revision != current_revision:
                    fail("event.revision")
                usage = {key: payload["usage"][key] for key in USAGE_KEYS}
                budget_error = usage_error(usage, budgets)
                if budget_error is not None:
                    raise BudgetStop(budget_error, usage)
                reason = payload["reason"]
                if reason == "success":
                    if not completed:
                        fail("ended.successWithoutComplete")
                    terminal = "success"
                else:
                    if completed:
                        fail("ended.afterComplete")
                    terminal = reason
                    display = []
                    verified_units = []
                    retry_view = None
                tickets = dict(usage)

            seen[seq] = frame
            next_seq += 1
            if revoke_after == seq:
                terminal = "revoked"
                error = None
                display = []
                verified_units = []
                retry_view = None
        if terminal is None:
            terminal = "incomplete"
            error = "stream.incomplete"
            display = []
            retry_view = None
            tickets = zero_tickets()
    except Fail as stop:
        terminal = "protocolError"
        error = stop.code
        display = []
        retry_view = None
        tickets = zero_tickets()
    except BudgetStop as stop:
        terminal = "budgetRejected"
        error = stop.code
        display = []
        retry_view = None
        tickets = dict(stop.usage)

    result.update({
        "terminal": terminal,
        "error": error,
        "display": [dict(unit) for unit in display],
        "retryableView": retry_view,
        "tickets": dict(tickets),
        "dropped": dropped,
    })
    return result


class SearchContractTests(unittest.TestCase):
    def test_pinned_fixture_hashes_are_repeatable_and_local(self):
        for version in VERSIONS:
            for name in FILES:
                path = CONTRACTS / f"v{version}" / name
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                self.assertEqual(
                    digest,
                    PINNED_SHA256[(version, name)],
                    f"fixture hash drift: {path}",
                )
        self.assertTrue(all(not pathlib.Path(p).is_absolute() for p in FILES))

    def test_schema_files_pin_envelope_version_and_switches(self):
        for version in VERSIONS:
            schema_dir = CONTRACTS / f"v{version}"
            request_schema = load_json(schema_dir / "request.schema.json")
            event_schema = load_json(schema_dir / "event.schema.json")
            self.assertEqual(request_schema["properties"]["version"]["const"], version)
            self.assertEqual(event_schema["properties"]["version"]["const"], version)
            self.assertEqual(event_schema["required"], REQUIRED_ENVELOPE)
            self.assertEqual(event_schema["properties"]["revision"]["enum"], [0, 1, 2])
            self.assertEqual(event_schema["properties"]["seq"]["minimum"], 1)
            self.assertEqual(event_schema["properties"]["seq"]["maximum"], 64)
            expected_kinds = H1_KINDS if version == 1 else H2_KINDS
            self.assertEqual(event_schema["properties"]["kind"]["enum"], expected_kinds)
            payload_refs = {
                item["if"]["properties"]["kind"]["const"]:
                    item["then"]["properties"]["payload"]["$ref"]
                for item in event_schema["allOf"]
            }
            self.assertEqual(sorted(payload_refs), sorted(expected_kinds))
            self.assertEqual(len(payload_refs), len(expected_kinds))
            request_properties = request_schema["properties"]
            self.assertEqual(
                request_properties["budgets"]["$ref"], "#/$defs/budgets"
            )
            budget_schema = request_schema["$defs"]["budgets"]
            self.assertEqual(sorted(budget_schema["required"]), sorted(BUDGET_CEILINGS))
            for field, ceiling in BUDGET_CEILINGS.items():
                self.assertEqual(
                    budget_schema["properties"][field]["maximum"], ceiling, field
                )
            caps = request_properties["capabilities"]
            self.assertEqual(sorted(caps["required"]), sorted(CAPABILITY_KEYS))
            if version == 1:
                self.assertEqual(request_properties["allowsOnlineTools"]["const"], False)
                self.assertEqual(caps["properties"]["canSealUnits"]["const"], False)
                defs = event_schema["$defs"]
                self.assertNotIn("verifiedUnitPayload", defs)
                self.assertNotIn("evidenceFrozenPayload", defs)
            else:
                self.assertEqual(request_properties["allowsOnlineTools"]["type"], "boolean")
                self.assertEqual(caps["properties"]["canSealUnits"]["type"], "boolean")
                defs = event_schema["$defs"]
                self.assertIn("verifiedUnitPayload", defs)
                self.assertIn("evidenceFrozenPayload", defs)

    def test_cases_are_well_formed_and_cover_required_scenarios(self):
        for version in VERSIONS:
            cases = load_cases(version)
            self.assertGreaterEqual(len(cases), 15)
            ids = [case["id"] for case in cases]
            self.assertEqual(len(ids), len(set(ids)))
            required_expect = {
                "terminal", "error", "display", "retryableView", "tickets", "dropped"
            }
            for case in cases:
                self.assertEqual(case["contractVersion"], version)
                self.assertEqual(case["protocol"], "H1" if version == 1 else "H2")
                self.assertTrue(case["description"])
                self.assertIn("request", case)
                self.assertIn("events", case)
                self.assertEqual(set(case["expect"]), required_expect)
                self.assertEqual(set(case["expect"]["tickets"]), set(USAGE_KEYS))
                for key in ("terminal", "retryableView", "dropped"):
                    self.assertIn(key, case["expect"])
            if version == 1:
                self.assertIn("v1.h1-final-answer-bridge", ids)
                self.assertIn("v1.h1-reject-h2-freeze-event", ids)
                self.assertIn("v1.h1-reject-verified-unit", ids)
            else:
                self.assertIn("v2.h2-seven-frame-trajectory", ids)
                seven = next(c for c in cases if c["id"] == "v2.h2-seven-frame-trajectory")
                self.assertEqual([e["seq"] for e in seven["events"]], list(range(1, 8)))
                self.assertEqual(
                    [e["revision"] for e in seven["events"]],
                    [1, 1, 2, 2, 2, 2, 2],
                )
                self.assertEqual(
                    [e["kind"] for e in seven["events"]],
                    ["evidenceReplaced", "candidatePatch", "evidenceReplaced",
                     "evidenceFrozen", "verifiedUnit", "complete", "ended"],
                )
                self.assertEqual(seven["events"][1]["payload"]["candidates"][0]["id"], "C7")
                self.assertEqual(seven["events"][4]["payload"]["ref"], "S2.1")
                self.assertEqual(seven["events"][5]["payload"]["units"][0]["ref"], "S2.1")
                self.assertEqual(seven["events"][6]["payload"]["reason"], "success")

    def test_all_cases_parse_match_schemas_and_satisfy_contract_semantics(self):
        for version in VERSIONS:
            schema_dir = CONTRACTS / f"v{version}"
            request_schema = load_json(schema_dir / "request.schema.json")
            event_schema = load_json(schema_dir / "event.schema.json")
            for case in load_cases(version):
                actual = evaluate_case(case, version, request_schema, event_schema)
                for field in ("terminal", "error", "display", "retryableView", "tickets", "dropped"):
                    self.assertEqual(
                        actual[field], case["expect"][field],
                        f"{case['id']}: {field}",
                    )
                request_schema_valid = schema_valid(
                    case["request"], request_schema, request_schema
                )
                expected_request_schema_valid = (
                    case["expect"]["terminal"] != "requestRejected"
                )
                self.assertEqual(
                    request_schema_valid,
                    expected_request_schema_valid,
                    f"{case['id']}: request schema validity",
                )

    def test_budget_ceilings_and_budget_delta_are_real_assertions(self):
        for version in VERSIONS:
            schema_dir = CONTRACTS / f"v{version}"
            request_schema = load_json(schema_dir / "request.schema.json")
            event_schema = load_json(schema_dir / "event.schema.json")
            cases = {case["id"]: case for case in load_cases(version)}
            prefix = "v1.h1" if version == 1 else "v2.h2"
            rejected_id = (
                "v1.h1-reject-budget-usage" if version == 1
                else "v2.h2-reject-budget-usage-model"
            )
            accepted = evaluate_case(
                cases[f"{prefix}-narrow-budget-accepted"], version,
                request_schema, event_schema,
            )
            rejected = evaluate_case(
                cases[rejected_id], version,
                request_schema, event_schema,
            )
            self.assertEqual(accepted["terminal"], "success")
            self.assertEqual([unit["ref"] for unit in accepted["display"]], ["S1.1"])
            self.assertIsNotNone(accepted["retryableView"])
            self.assertEqual(rejected["terminal"], "budgetRejected")
            self.assertEqual(rejected["error"], "budget.maxModelDispatches")
            self.assertEqual(rejected["display"], [])
            self.assertIsNone(rejected["retryableView"])
            self.assertEqual(rejected["tickets"], accepted["tickets"])
            over = cases[f"{prefix}-reject-request-budget-ceiling"]
            actual = evaluate_case(over, version, request_schema, event_schema)
            self.assertEqual(actual["terminal"], "requestRejected")
            self.assertEqual(actual["error"], "request.budget.exceedsCeiling")

    def test_fixtures_are_fictional_local_and_do_not_cross_workspaces(self):
        for version in VERSIONS:
            for name in FILES:
                text = (CONTRACTS / f"v{version}" / name).read_text(encoding="utf-8")
                self.assertNotIn("/Users/", text)
                self.assertNotIn("Opencode project", text)
                self.assertNotIn("NewsBar", text)
                self.assertNotIn("Bearer ", text)
                self.assertNotIn("sk-", text)
        for case in load_cases(2):
            text = canonical(case)
            for forbidden in ("apiKey", "password", "token"):
                self.assertNotIn(forbidden, text)
        for version in VERSIONS:
            urls = re.findall(r'https://[^"\s]+', canonical(load_cases(version)))
            self.assertTrue(urls, f"expected fictional URLs in v{version} cases")
            for url in urls:
                self.assertTrue(
                    url.startswith("https://news.example/"),
                    f"non-fictional URL in v{version} cases: {url}",
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
