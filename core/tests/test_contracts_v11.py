"""WP3.1: API 1.1 is validated independently of the frozen 1.0: explicit negotiation, a deterministic merge, strict conditional shapes, the coverage-to-limitation rules,
a content-free check on every new field, OpenAPI 1.1 parity with 1.0 and the specification vectors of the 1.1 signing rule. Contract and schema tests only: nothing here serves
a route or changes the runtime."""

from __future__ import annotations

import copy
import hashlib
import json
import re

import pytest
import yaml
from openapi_spec_validator import validate as validate_openapi

from atlas_core import contracts, identity
from atlas_core.contracts import ContractBuildError, ContractError, UnsupportedVersion

DIR = contracts.contracts_dir()
BASE = json.loads((DIR / "atlas-contracts.schema.json").read_text())
DELTA = json.loads((DIR / "atlas-contracts.1.1.delta.schema.json").read_text())
SHA = "a" * 64
T = "2026-11-20T10:00:00Z"


def ok(name: str, value, version: str = "1.1") -> None:
    contracts.validate(name, value, version)


def bad(name: str, value, version: str = "1.1") -> None:
    with pytest.raises(ContractError):
        contracts.validate(name, value, version)


# ---- negotiation (specified; the runtime is unchanged) ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("requested", "advertised", "applied"), [(None, ("1.0",), "1.0"), ("1.0", ("1.0",), "1.0"), ("1.1", ("1.0", "1.1"), "1.1"), (None, ("1.0", "1.1"), "1.0")]
)
def test_negotiation_selects_a_version_only_from_what_is_asked_and_advertised(requested, advertised, applied):
    assert contracts.negotiate(requested, advertised) == applied


@pytest.mark.parametrize("requested", ["1.1", "1.2", "2", "2.0", "", " 1.0", "1.1,1.1", "1.0, 1.1", "garbage", 1.0, 11, ["1.1"], b"1.1", True])
def test_negotiation_fails_closed_on_anything_else_and_on_1_1_when_it_is_not_advertised(requested):
    with pytest.raises(UnsupportedVersion):
        contracts.negotiate(requested, ("1.0",))


# ---- the deterministic merge ---------------------------------------------------------------------------------------------------------------------------
def tiny_base() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://x.invalid/1.0",
        "title": "t",
        "$defs": {"A": {"type": "string"}, "B": {"$ref": "#/$defs/A"}},
    }


def tiny_delta(**over) -> dict:
    delta = {"x-overrides": ["A"], "x-additions": ["C"], "$defs": {"A": {"type": "integer"}, "C": {"$ref": "#/$defs/B"}}}
    delta.update(over)
    return delta


def test_the_merge_replaces_only_the_listed_names_adds_the_new_ones_and_keeps_the_root_metadata():
    base = tiny_base()
    before = copy.deepcopy(base)
    merged = contracts.build_1_1(base, tiny_delta())
    assert base == before  # never mutated
    assert {k: v for k, v in merged.items() if k != "$defs"} == {k: v for k, v in before.items() if k != "$defs"}
    assert merged["$defs"] == {"A": {"type": "integer"}, "B": {"$ref": "#/$defs/A"}, "C": {"$ref": "#/$defs/B"}}  # B is untouched and now sees the replaced A
    assert json.dumps(merged) == json.dumps(contracts.build_1_1(tiny_base(), tiny_delta()))  # deterministic, key order included


@pytest.mark.parametrize(
    "delta",
    [
        tiny_delta(**{"x-overrides": ["A", "A"]}),  # duplicate override
        tiny_delta(**{"x-additions": ["C", "C"]}),  # duplicate addition
        tiny_delta(**{"x-overrides": ["Z"], "$defs": {"Z": {"type": "string"}, "C": {"type": "string"}}}),  # override that 1.0 does not have
        tiny_delta(**{"x-additions": ["B"], "$defs": {"A": {"type": "integer"}, "B": {"type": "string"}}}),  # addition that collides with 1.0
        tiny_delta(**{"x-overrides": ["A"], "x-additions": ["A"]}),  # a name in both lists
        tiny_delta(**{"$defs": {"A": {"type": "integer"}, "C": {"type": "string"}, "D": {"type": "string"}}}),  # a definition in neither list
        tiny_delta(**{"$defs": {"A": {"type": "integer"}}}),  # a listed name without a definition
        tiny_delta(**{"$defs": {"A": {"type": "integer"}, "C": {"$ref": "#/$defs/Nowhere"}}}),  # a dangling reference
        tiny_delta(**{"$defs": {"A": {"type": "integer"}, "C": {"$ref": "other.json#/$defs/X"}}}),  # a reference that leaves the document
        tiny_delta(**{"$defs": {"A": {"type": "no-such-type"}, "C": {"type": "string"}}}),  # not a valid schema
        {"x-overrides": ["A"], "x-additions": ["C"]},  # no $defs
        {"x-overrides": "A", "x-additions": ["C"], "$defs": {}},  # a list that is not a list
    ],
)
def test_the_merge_refuses_every_delta_that_does_not_apply_cleanly(delta):
    with pytest.raises(ContractBuildError):
        contracts.build_1_1(tiny_base(), delta)


def test_the_real_delta_applies_to_the_real_1_0_document_and_the_committed_1_1_document_is_exactly_that_merge():
    merged = contracts.build_1_1(BASE, DELTA)
    assert json.loads((DIR / "atlas-contracts.1.1.schema.json").read_text()) == merged
    assert set(BASE["$defs"]) < set(merged["$defs"]) and set(DELTA["x-overrides"]) | set(DELTA["x-additions"]) == set(DELTA["$defs"])
    untouched = set(BASE["$defs"]) - set(DELTA["x-overrides"])
    assert all(merged["$defs"][name] == BASE["$defs"][name] for name in untouched)


# ---- a replaced type accepts everything the 1.0 type accepted, except where a field is newly required -------------------------------------------------
@pytest.mark.parametrize("name", ["Limitation", "ErrorCode"])
def test_a_replaced_enumeration_only_adds_values(name):
    old, new = BASE["$defs"][name]["enum"], contracts._document("1.1")["$defs"][name]["enum"]
    assert new[: len(old)] == old and len(new) > len(old)


@pytest.mark.parametrize("name", ["SafeEvent", "AnswerEnvelope", "Locator"])
def test_a_replaced_object_keeps_every_1_0_property(name):
    old = BASE["$defs"][name]["properties"]
    new = contracts._document("1.1")["$defs"][name]
    props = new["properties"] if "properties" in new else new["anyOf"][0]["properties"]
    assert set(old) <= set(props)
    if name == "AnswerEnvelope":
        assert new["required"] == [*BASE["$defs"][name]["required"], "coverage"]


# ---- Coverage ------------------------------------------------------------------------------------------------------------------------------------------
def cov(state="complete", searched=3, total=3, pending=(), failed=()):
    return {
        "state": state,
        "searched": searched,
        "total": total,
        "pending": [{"category": c, "count": 1} for c in pending],
        "failed": [{"reason_code": r, "count": 1} for r in failed],
        "as_of": T,
    }


@pytest.mark.parametrize(
    "value",
    [
        cov(),
        cov("indexing", 2, None, ("not_yet_indexed",)),
        cov("indexing", 0, 0),
        cov("partial", 3, 3, ("attachments",)),
        cov("partial", 3, 3, (), ("encrypted",)),
        cov("partial", 1, 9, ("unsupported_source", "os_access")),
    ],
)
def test_coverage_accepts_its_three_states(value):
    ok("Coverage", value)


@pytest.mark.parametrize(
    "value",
    [
        {**cov(), "state": "done"},
        {**cov(), "searched": -1},
        {**cov(), "total": -1},
        {**cov(), "extra": 1},
        {k: v for k, v in cov().items() if k != "as_of"},
        {k: v for k, v in cov().items() if k != "failed"},
        {**cov("partial", pending=("somewhere",))},
        {**cov("partial", failed=("badreason",))},
        cov("complete", pending=("attachments",)),  # complete with something pending
        cov("complete", failed=("corrupt",)),  # complete with something failed
        cov("partial"),  # partial with nothing pending and nothing failed
        {**cov(), "pending": [{"category": "attachments", "count": -1}]},
        {**cov(), "pending": [{"category": "attachments", "count": 1, "name": "x.pdf"}]},  # no free text
    ],
)
def test_coverage_refuses_every_malformed_or_contradictory_value(value):
    bad("Coverage", value)


# ---- AnswerEnvelope: the coverage-to-limitation rules --------------------------------------------------------------------------------------------------
def envelope(coverage=None, limitations=(), **over):
    value = {
        "task_id": "task00001", "answer": "x", "citations": [], "verification": {"status": "verified", "unproven_figures": [], "unproven_dates": [], "citation_failures": []},
        "language": {"support_status": "unmeasured"}, "limitations": list(limitations), "not_searched": [], "coverage": coverage if coverage is not None else cov(),
    }  # fmt: skip
    return {**value, **over}


VALID_MAPPINGS = [
    (cov(), ()),
    (cov(), ("context_truncated",)),
    (cov("indexing", 2, None, ("not_yet_indexed",)), ("indexing_incomplete",)),
    (cov("partial", 3, 3, ("attachments",)), ("attachment_pending",)),
    (cov("partial", 3, 3, ("unsupported_source",)), ("source_unsupported",)),
    (cov("partial", 3, 3, ("os_access",)), ("os_access_missing",)),
    (cov("partial", 3, 3, (), ("corrupt",)), ("partial_work",)),
    (cov("partial", 3, 9, ("not_yet_indexed",)), ("partial_work",)),
    (
        cov("partial", 3, 9, ("attachments", "unsupported_source", "os_access"), ("timeout",)),
        ("attachment_pending", "source_unsupported", "os_access_missing", "partial_work"),
    ),
]
INVALID_MAPPINGS = [
    (cov("indexing", 2, None, ("not_yet_indexed",)), ()),  # indexing without indexing_incomplete
    (cov("partial", 3, 3, ("attachments",)), ("indexing_incomplete",)),  # indexing_incomplete with a partial state
    (cov(), ("indexing_incomplete",)),  # ... or a complete one
    (cov("partial", 3, 3, ("attachments",)), ()),  # a pending category without its limitation
    (cov("partial", 3, 3, ("unsupported_source",)), ("partial_work",)),
    (cov("partial", 3, 3, ("os_access",)), ("source_unsupported",)),
    (cov("partial", 3, 3, (), ("corrupt",)), ()),  # failed items without partial_work
    (cov("partial", 3, 9, ("not_yet_indexed",)), ()),  # not_yet_indexed in a partial answer without partial_work
    (cov("partial", 3, 3, ("attachments", "os_access"), ()), ("attachment_pending",)),  # one of two categories disclosed
    (cov("partial", 3, 3, ("attachments",)), ("attachment_pending", "os_access_missing")),  # a limitation without its cause (contradictory)
    (cov("partial", 3, 3, ("attachments",)), ("attachment_pending", "source_unsupported")),
    (cov(), ("attachment_pending",)),  # complete with a pending limitation
    (cov(), ("source_unsupported",)),
    (cov(), ("os_access_missing",)),
]


@pytest.mark.parametrize(("coverage", "limitations"), VALID_MAPPINGS)
def test_an_answer_whose_limitations_match_its_coverage_is_valid(coverage, limitations):
    ok("AnswerEnvelope", envelope(coverage, limitations))


@pytest.mark.parametrize(("coverage", "limitations"), INVALID_MAPPINGS)
def test_an_answer_with_a_missing_or_contradictory_limitation_is_refused(coverage, limitations):
    bad("AnswerEnvelope", envelope(coverage, limitations))


def test_a_1_1_answer_needs_coverage_and_the_model_descriptor_is_optional():
    ok("AnswerEnvelope", envelope())
    ok("AnswerEnvelope", envelope(model={"model_id": "main-27b", "role": "main", "runtime": "mlx"}))
    without = envelope()
    del without["coverage"]
    bad("AnswerEnvelope", without)
    bad("AnswerEnvelope", envelope(model={"model_id": "main-27b", "role": "main", "runtime": "mlx", "prompt": "secret"}))


def test_a_1_0_shaped_answer_is_refused_by_1_1_and_still_valid_in_1_0_which_never_sees_the_1_1_requirement():
    old = envelope()
    del old["coverage"]
    bad("AnswerEnvelope", old, "1.1")
    ok("AnswerEnvelope", old, "1.0")
    with pytest.raises(ContractError):
        contracts.validate("AnswerEnvelope", envelope(), "1.0")  # a field that does not exist in 1.0 is refused there
    with pytest.raises(ContractError):
        contracts.validate("AnswerEnvelope", envelope())  # the default is 1.0


# ---- ModelDescriptor, IndexStatus, consent shapes ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", [{"model_id": "m", "role": "ab", "runtime": "stub"}, {"model_id": "Main_27B.q4:1", "role": "fast_path", "runtime": "mlx"}])
def test_the_model_descriptor_accepts_ids_and_roles_and_the_two_runtimes(value):
    ok("ModelDescriptor", value)


@pytest.mark.parametrize(
    "value",
    [
        {"model_id": "m", "role": "main"},
        {"model_id": "m", "role": "main", "runtime": "ollama"},
        {"model_id": "has space", "role": "main", "runtime": "mlx"},
        {"model_id": "/Users/someone/model", "role": "main", "runtime": "mlx"},
        {"model_id": "x" * 65, "role": "main", "runtime": "mlx"},
        {"model_id": "m", "role": "Main", "runtime": "mlx"},
        {"model_id": "m", "role": "main", "runtime": "mlx", "prompt": "what is my balance"},
        {"model_id": "m", "role": "main", "runtime": "mlx", "digest": "1"},
    ],
)
def test_the_model_descriptor_refuses_content_paths_and_extra_fields(value):
    bad("ModelDescriptor", value)


@pytest.mark.parametrize(
    "value",
    [
        {"state": "idle", "indexed": 0, "total": 0, "newest_indexed": None, "failed": []},
        {"state": "building", "indexed": 5, "total": None, "newest_indexed": T, "failed": [{"reason_code": "timeout", "count": 2}]},
    ],
)
def test_the_index_status_shape(value):
    ok("IndexStatus", value)


@pytest.mark.parametrize(
    "value",
    [
        {"state": "busy", "indexed": 0, "total": 0, "newest_indexed": None, "failed": []},
        {"state": "idle", "indexed": -1, "total": 0, "newest_indexed": None, "failed": []},
        {"state": "idle", "indexed": 0, "total": 0, "failed": []},
        {"state": "idle", "indexed": 0, "total": 0, "newest_indexed": "yesterday", "failed": []},
        {"state": "idle", "indexed": 0, "total": 0, "newest_indexed": None, "failed": [{"reason_code": "x.pdf", "count": 1}]},
        {"state": "idle", "indexed": 0, "total": 0, "newest_indexed": None, "failed": [], "path": "/x"},
    ],
)
def test_the_index_status_refuses_bad_values_and_free_text(value):
    bad("IndexStatus", value)


def grant_value():
    return {
        "grant_id": "grant0001",
        "source_type": "documents",
        "max_sensitivity": "medium",
        "designated_by": "owner",
        "purpose": "answer_question",
        "issued_at": T,
        "expires_at": None,
        "revoked": False,
    }


def test_the_consent_shapes_exist_in_1_1_only_and_refuse_bad_values():
    ok("ConsentRequest", {"sources": ["documents", "mail"]})
    for value in ({"sources": []}, {"sources": ["documents", "documents"]}, {"sources": ["Documents"]}, {"sources": ["documents"], "folders": ["/x"]}, {}):
        bad("ConsentRequest", value)
    ok(
        "ConsentState",
        {
            "grants": [grant_value()],
            "sources": [{"source_type": "documents", "os_access": "granted"}, {"source_type": "mail", "os_access": "unknown"}],
            "explanation": {"local_processing": "on_device", "internet_use": "only_when_asked", "source_access": "per_source_grant"},
        },
    )
    explained = {"local_processing": "on_device", "internet_use": "only_when_asked", "source_access": "per_source_grant"}
    for value in (
        {"grants": [], "sources": [{"source_type": "mail", "os_access": "denied"}], "explanation": explained},
        {"grants": [{"grant_id": "g"}], "sources": [], "explanation": explained},
        {"grants": [], "sources": [], "explanation": {**explained, "internet_use": "always"}},
        {"grants": []},
    ):
        bad("ConsentState", value)
    for name in ("ConsentRequest", "ConsentState", "IndexStatus", "ModelDescriptor", "Coverage"):
        assert name not in contracts.type_names("1.0")


# ---- Locator: conditional requirements and irrelevant fields -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        {"kind": "page", "page": 1},
        {"kind": "block", "block": 0},
        {"kind": "message_part", "message_part": "body"},
        {"kind": "message_part", "message_part": "body", "quoted": True},
        {"kind": "span_only"},
        {"kind": "header_field", "header": "from", "authenticity": "claimed"},
        {"kind": "header_field", "header": "message_id", "authenticity": "claimed"},
        {"kind": "attachment_part", "attachment_id": "attach0001"},
        {"kind": "attachment_part", "attachment_id": "attach0001", "page": 2},
        {"kind": "attachment_part", "attachment_id": "attach0001", "block": 3},
        {"kind": "sheet_cell", "sheet": 0, "cell": "B7"},
        {"kind": "sheet_cell", "sheet": 3, "cell": "AA120"},
    ],
)
def test_every_valid_locator_shape(value):
    ok("Locator", value)


@pytest.mark.parametrize(
    "value",
    [
        {"kind": "header_field"},  # missing header and authenticity
        {"kind": "header_field", "header": "from"},  # missing authenticity
        {"kind": "header_field", "authenticity": "claimed"},  # missing header
        {"kind": "header_field", "header": "from", "authenticity": "verified"},  # authenticity other than claimed
        {"kind": "header_field", "header": "cc", "authenticity": "claimed"},
        {"kind": "attachment_part"},  # missing attachment_id
        {"kind": "attachment_part", "attachment_id": "short"},
        {"kind": "sheet_cell", "cell": "B7"},  # missing sheet
        {"kind": "sheet_cell", "sheet": 0},  # missing cell
        {"kind": "sheet_cell", "sheet": "Salaries", "cell": "B7"},  # a sheet name is content of the owner
        {"kind": "sheet_cell", "sheet": 0, "cell": "7B"},
        {"kind": "sheet_cell", "sheet": 0, "cell": "B0"},
        {"kind": "page", "header": "from"},  # a new field on an old kind
        {"kind": "page", "page": 1, "authenticity": "claimed"},
        {"kind": "block", "block": 0, "cell": "A1"},
        {"kind": "message_part", "message_part": "body", "attachment_id": "attach0001"},
        {"kind": "page", "page": 1, "quoted": True},  # quoted only on message_part
        {"kind": "span_only", "quoted": False},
        {"kind": "header_field", "header": "from", "authenticity": "claimed", "quoted": True},
        {"kind": "header_field", "header": "from", "authenticity": "claimed", "page": 1},
        {"kind": "attachment_part", "attachment_id": "attach0001", "cell": "A1"},
        {"kind": "sheet_cell", "sheet": 0, "cell": "A1", "page": 1},
        {"kind": "unknown_kind"},
    ],
)
def test_a_locator_missing_a_required_field_or_carrying_an_irrelevant_one_is_refused(value):
    bad("Locator", value)


@pytest.mark.parametrize(
    "value", [{"kind": "page", "page": 1}, {"kind": "block", "block": 4}, {"kind": "message_part", "message_part": "thread"}, {"kind": "span_only"}]
)
def test_every_1_0_locator_stays_valid_in_1_1_and_an_evidence_reference_uses_the_new_kinds(value):
    ok("Locator", value, "1.0")
    ok("Locator", value, "1.1")
    ok(
        "EvidenceRef",
        {
            "source_id": "source0001",
            "source_type": "mail",
            "version_sha256": SHA,
            "locator": {"kind": "header_field", "header": "date", "authenticity": "claimed"},
            "span": {"start": 0, "end": 4},
        },
    )
    bad(
        "EvidenceRef",
        {
            "source_id": "source0001",
            "source_type": "mail",
            "version_sha256": SHA,
            "locator": {"kind": "header_field", "header": "date", "authenticity": "claimed"},
            "span": {"start": 0, "end": 4},
        },
        "1.0",
    )


# ---- Limitation, ErrorCode, SafeEvent ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value", ["indexing_incomplete", "source_unsupported", "os_access_missing", "attachment_pending", "partial_work", "attachments_not_searched"]
)
def test_new_and_old_limitations_are_valid_in_1_1_and_the_new_ones_only_there(value):
    ok("Limitation", value)
    if value in ("indexing_incomplete", "source_unsupported", "os_access_missing", "attachment_pending"):
        bad("Limitation", value, "1.0")
    bad("Limitation", "made_up_limitation")


@pytest.mark.parametrize("value", ["os_access_missing", "index_unavailable", "unsupported_version"])
def test_new_and_old_error_codes(value):
    ok("ErrorCode", value)
    assert (value in ("unsupported_version",)) == (_valid("ErrorCode", value, "1.0"))
    bad("ErrorCode", "made_up_error")


def _valid(name: str, value, version: str) -> bool:
    try:
        contracts.validate(name, value, version)
    except ContractError:
        return False
    return True


def event(**fields):
    return {"event": "api.request", "component": "api", "correlation_id": "corr00001", **fields}


@pytest.mark.parametrize(
    "value",
    [
        event(event="consent.changed", component="consent", action="granted", source_type="documents"),
        event(event="consent.changed", component="consent", action="revoked", source_type="mail"),
        event(event="model.routed", component="model", role="main", model_id="main-27b"),
        event(event="egress.decision", component="egress", decision="deny", reason_code="leak_check", destination_class="search_provider"),
        event(),
        event(event="task.created", component="tasks", count=2, duration_ms=1.5),
    ],
)
def test_new_and_old_safe_events_are_valid_in_1_1(value):
    ok("SafeEvent", value)


@pytest.mark.parametrize(
    "value",
    [
        event(event="consent.changed", component="consent", action="renamed", source_type="documents"),
        event(event="model.routed", component="model", role="main", model_id="has space"),
        event(event="model.routed", component="model", prompt="what is my balance"),
        event(event="egress.decision", component="egress", destination_class="evil.example"),
        event(event="egress.decision", component="egress", url="https://evil.example/?d=secret"),
        event(event="egress.decision", component="egress", query="my statement"),
        event(event="not.an.event"),
        event(component="nowhere"),
        event(source_type="Documents"),
        event(role="Main Role"),
    ],
)
def test_a_safe_event_cannot_carry_content_a_host_a_url_or_a_free_text_field(value):
    bad("SafeEvent", value)
    assert not _valid("SafeEvent", event(event="model.routed", component="model", role="main", model_id="m"), "1.0")  # the new events exist only in 1.1


def new_string_fields(node, path="", out=None):
    """Every string schema in `node` that is not an enumeration, a constant, a pattern, a reference or a date-time (so it could carry free text)."""
    out = [] if out is None else out
    if isinstance(node, dict):
        if node.get("type") == "string" and not (set(node) & {"enum", "const", "pattern", "format"}):
            out.append(path)
        for key, value in node.items():
            new_string_fields(value, f"{path}/{key}", out)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            new_string_fields(value, f"{path}/{index}", out)
    return out


# These route payloads explicitly carry the requested cited span, public research text, a fixed-template explanation or an owner-granted relative path.
# News briefs are bounded public editorial copy from the bundled catalogue only; the GET route accepts no private input and returns no model-generated text.
# None of these fields is permitted as log content. Owner object maps are enumerated separately below.
ALLOWED_FREE_TEXT = {
    # the Mail screen: the owner's own mail to the owner on the local socket; never logged.
    "MailList/properties/messages/items/properties/from",
    "MailList/properties/messages/items/properties/subject",
    "MailList/properties/messages/items/properties/snippet",
    "MailList/properties/messages/items/properties/held",
    "MailList/properties/messages/items/properties/attachments/items/properties/name",
    "MailList/properties/messages/items/properties/attachments/items/properties/mime",
    "MailMessage/properties/from",
    "MailMessage/properties/subject",
    "MailMessage/properties/snippet",
    "MailMessage/properties/held",
    "MailMessage/properties/attachments/items/properties/name",
    "MailMessage/properties/attachments/items/properties/mime",
    "MailMessage/properties/text",
    "MailMessage/properties/to",
    "MailMessage/properties/cc",
    "MailMessage/properties/thread_id",
    "MailMessage/properties/message_id_header",
    "MailMessage/properties/references",
    "MailListRequest/properties/query",
    "MailAttachment/properties/name",
    "MailAttachment/properties/mime",
    "MailAttachment/properties/data_base64",
    # MAIL-04: the owner's own draft (recipients, words, reply headers), owner only on the local socket, encrypted at rest, never logged.
    "MailDraftSave/properties/to/items",
    "MailDraftSave/properties/cc/items",
    "MailDraftSave/properties/bcc/items",
    "MailDraftSave/properties/subject",
    "MailDraftSave/properties/body",
    "MailDraft/properties/to/items",
    "MailDraft/properties/cc/items",
    "MailDraft/properties/bcc/items",
    "MailDraft/properties/subject",
    "MailDraft/properties/body",
    "MailDraft/properties/thread_id",
    "MailDraft/properties/in_reply_to",
    "MailDraft/properties/references",
    "MailDraftList/properties/drafts/items/properties/to/items",
    "MailDraftList/properties/drafts/items/properties/subject",
    # MAIL-10: the name of a mail attachment that was not opened, shown to the owner in Settings with the reason; owner only, never logged.
    "Watcher/properties/unopened/items/properties/name",
    # /v1/sources: the source's fixed name, its state in fixed words and the fixed next step; owner only, no record text.
    "SourceRow/properties/title",
    "SourceRow/properties/detail",
    "SourceRow/properties/explain_next",
    # CHAT-01: the asking client's own task: the words Atlas searched for and the title of each item it read, under the same grants as the answer; never logged.
    "TaskWork/properties/steps/items/properties/query",
    "TaskWork/properties/steps/items/properties/title",
    # INS-01: insight card wording, written by the local model only from code-computed facts (value and action are computed or enumerated); owner or paired device, never logged.
    "InsightList/properties/cards/items/properties/title",
    "InsightList/properties/cards/items/properties/detail",
    # PAGE-01: page visual titles and values are fixed templates or computed numbers and dates; item labels carry months, measure names, quote numbers or the owner's
    # document names (the documents page). Insight card wording is the INS-01 wording above. Owner or enrolled paired device only; never logged.
    "PageView/properties/groups/items/properties/title",  # one of the fixed group names
    "PageView/properties/groups/items/properties/items/items/properties/name",  # a file name in the owner's own folder
    "PageView/properties/groups/items/properties/items/items/properties/note",  # the party, sum or day of a ledger entry
    "PageView/properties/visuals/items/anyOf/0/properties/title",
    "PageView/properties/visuals/items/anyOf/0/properties/value",
    "PageView/properties/visuals/items/anyOf/0/properties/items/items/properties/label",
    "PageView/properties/visuals/items/anyOf/0/properties/items/items/properties/value",
    # PAGE-01: a photo place group's label: the index's place name, or the local model's name of at most a few words with no digit (photo_timeline.place_groups), or a month label; no coordinates. Owner or paired device, never logged.
    "PhotoTimeline/oneOf/1/properties/places/items/properties/label",
    "PhotoTimeline/oneOf/1/properties/events/items/properties/place",  # the same place name, or empty
    # PAGE-01: the owner's own transaction category name, shown on the money page donut only; owner or paired device, never logged.
    "FinanceSummary/properties/categories/properties/rows/items/properties/category",
    # PAGE-01: the input a visual needs, a fixed sentence per visual name (pages.MISSING_NEEDS); never an owner's record text.
    "PageView/properties/missing/items/properties/needs",
    # PAGE-01 Travel map: the pin title is the owner's trip title or destination name, the detail is the trip's start date and computed weather line;
    # the pin id is the owner's trip record id. Owner or enrolled paired device on the Travel page only, never logged.
    "PageView/properties/visuals/items/anyOf/1/properties/title",
    "PageView/properties/visuals/items/anyOf/1/properties/value",
    "PageView/properties/visuals/items/anyOf/1/properties/items/items/properties/id",
    "PageView/properties/visuals/items/anyOf/1/properties/items/items/properties/title",
    "PageView/properties/visuals/items/anyOf/1/properties/items/items/properties/detail",
    "PageView/properties/insights/items/properties/title",
    "PageView/properties/insights/items/properties/detail",
    # Mail useful items: the sender as the owner's mailbox shows it, owner local socket only, never logged (subject and body are never returned).
    "MailUseful/properties/items/items/properties/sender",
    # UC-061 / UC-062: the owner's task words and choices, and the checked plan made from them; owner only, local socket, never logged.
    "OwnerTaskPlanRequest/oneOf/0/properties/task",
    "OwnerTaskPlanRequest/oneOf/0/properties/pages/items",
    "OwnerTaskPlanRequest/oneOf/0/properties/terms/items",
    "OwnerTaskPlanRequest/oneOf/0/properties/fact_names/items",
    "OwnerTaskPlanRequest/oneOf/0/properties/form/properties/url",
    "OwnerTaskPlanRequest/oneOf/0/properties/form/properties/control",
    "OwnerTaskPlanRequest/oneOf/0/properties/form/properties/fields/items/properties/selector",
    "OwnerTaskPlanRequest/oneOf/0/properties/form/properties/fields/items/properties/fact",
    "OwnerTaskPlanRequest/oneOf/1/properties/task",
    "OwnerTaskPlanRequest/oneOf/1/properties/text",
    "OwnerTaskPlanRequest/oneOf/1/properties/button",
    "OwnerTaskPlan/properties/sources/items",
    "OwnerTaskPlan/properties/terms/items",
    "OwnerTaskPlan/properties/constraints/items/properties/label",
    "OwnerTaskPlan/properties/constraints/items/properties/contains",
    "OwnerTaskPlan/properties/form/oneOf/0/properties/url",
    "OwnerTaskPlan/properties/form/oneOf/0/properties/control",
    "OwnerTaskPlan/properties/form/oneOf/0/properties/fields/items/properties/selector",
    "OwnerTaskPlan/properties/form/oneOf/0/properties/fields/items/properties/fact",
    "OwnerTaskPlan/properties/steps/items/properties/value",
    "HouseholdQuoteEvidence/properties/lines/items/properties/excerpt",  # owner-only exact selected quote evidence, never logged
    "FinancePaperSource/properties/path",  # UC-017 selected owner document relative locator, never logged
    "FinancePaperSource/properties/lines/items/properties/text",  # exact selected source text, owner only
    "TravelEvidence/properties/quotes/items/properties/name",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/provider",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/reference",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/lines/items/properties/text",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/unread/items/properties/name",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/stated",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/total",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/refund",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/loss",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "TravelEvidence/properties/quotes/items/properties/refund_until",  # SCR-05: the owner's own document text, bounded, owner only, never logged
    "EnergyRooms/properties/held_assignments/items/properties/room",  # UC-052 held owner-reviewed labels, never active or logged
    "EnergyRooms/properties/assignments/items/properties/room",  # UC-052 owner-entered room label, encrypted local workspace
    "EnergyRoomsChange/properties/room",
    # Owner-only exact invoice evidence, never sent or logged; scoped local receipt refreshed under its grant.
    "InvoiceMonitorView/properties/receipts/items/properties/title",
    "InvoiceMonitorView/properties/receipts/items/properties/reason",
    "InvoiceMonitorView/properties/receipts/items/properties/next_step",
    "InvoiceMonitorView/properties/receipts/items/properties/locator",
    # UC-058: the same owner-only exact evidence for each follow-up item, read again from the current source; never logged.
    "InvoiceMonitorView/properties/follow_ups/items/properties/title",
    "InvoiceMonitorView/properties/follow_ups/items/properties/reason",
    "InvoiceMonitorView/properties/follow_ups/items/properties/next_step",
    "InvoiceMonitorView/properties/follow_ups/items/properties/source_id",
    "InvoiceMonitorView/properties/follow_ups/items/properties/locator",
    "FollowUpReview/properties/interests/items",  # UC-058 owner-entered interest words of their own reviewed plan; never logged
    # UC-064: explicit bounded owner-only transient practice input and suggestion output; no logs or memory.
    "PracticeRequest/oneOf/0/properties/goal",
    "PracticeRequest/oneOf/1/properties/answer",
    "PracticeRequest/oneOf/1/properties/adjustment",
    "PracticeRequest/oneOf/2/properties/notes",
    "PracticeEvidence/properties/excerpt",
    "PracticeEvidence/properties/label",
    "PracticeTurn/properties/question",
    "PracticeTurn/properties/feedback",
    "PracticeTurn/properties/draft_notes",
    "PracticeTurn/properties/note_suggestions",  # owner-only ephemeral coaching suggestions, clearly unverified; never logged
    "PracticeTurn/properties/answer",
    "PracticeTurn/properties/adjustment",
    "PracticeSession/properties/setup/properties/goal",
    "PracticeSession/properties/notes",
    # The Core's fetch: the owner's typed query, and the titles and passage text it returns. Owner-only, local socket, never logged or relayed.
    "FetchRequest/properties/query",
    "FetchResult/properties/results/items/properties/title",
    "FetchResult/properties/results/items/properties/text",
    "GoalPreviewRequest/properties/photo_text",  # owner-confirmed local photo transcription
    "GoalPreviewRequest/properties/document_text",  # reviewed document on owner-only read path
    "ProviderDomainQuestion/properties/document_text",  # exact reviewed file, local owner socket only
    "ProviderDomainEvidence/properties/document_quotes/items",  # verified excerpts from that file
    # These are signed owner-only local messages; they cannot be logged or sent over the paired-device relay.
    # The owner's own draft text: a signed owner-only local request, kept encrypted in Atlas, never sent, logged or relayed (UC-024).
    "OccasionDraftRequest/properties/body",
    "OccasionDraftDetail/properties/body",
    "OccasionDraftEditRequest/properties/body",  # the owner's own edited draft text, sent to the Core over the local signed link only (UC-024)
    "OccasionPreferenceList/properties/preferences/items/properties/text",  # the owner's own preference text, shown to the owner only (UC-024)
    # the owner's own draft text, revealed only by the signed owner-only open route (UC-024)
    "DirectMailSearch/properties/query",
    "DirectMailQuestion/properties/question",
    "DirectMailEvidence/properties/quotes/items",
    "RestrictedDomainQuestion/properties/question",  # owner-typed question for one owner-authorised domain, local owner socket only, never logged
    "RestrictedDomainQuestion/properties/lines/items",  # the owner-approved redacted lines of that domain, local owner socket only, never logged
    "DirectMailCompare/properties/text",
    "DirectMailCompare/properties/question",
    "DirectMailPairedEvidence/properties/document_quotes/items",
    "DirectMailPairedEvidence/properties/mail_quotes/items",
    "PickedTextQuestion/properties/text",
    "PickedTextQuestion/properties/question",
    "ProviderDomainQuestion/properties/question",
    "ProviderDomainEvidence/properties/mail_quotes/items",
    "ProviderDomainEvidence/properties/domain_citations/items/properties/quote",
    "OfflineSampleEvidence/properties/quotes/items",
    "PickedDomainQuestion/properties/text",
    "PickedDomainQuestion/properties/question",
    "PickedDomainEvidence/properties/file_quotes/items",
    "PickedDomainEvidence/properties/domain_citations/items/properties/quote",
    "DirectMailOriginal/properties/text",
    "DirectMailOriginal/properties/subject",  # inert label from the one selected original, owner only
    # Bounded label or text from a single selected attachment, only on the owner socket.
    "DirectMailAttachmentResult/oneOf/0/properties/choices/items/properties/name",
    "DirectMailAttachmentResult/oneOf/1/properties/name",
    "DirectMailAttachmentResult/oneOf/1/properties/text",
    "DirectMailAttachmentResult/oneOf/2/properties/name",
    "DirectMailAttachmentResult/oneOf/3/properties/name",
    "WikipediaSearchRequest/properties/query",  # exact, explicitly entered public form text; owner only, no journaling
    "LocalCalendarTargets/properties/calendars/items/properties/label",  # private authorised local calendar display label
    "XLiveResult/properties/posts/items/properties/text",  # requested bounded untrusted provider text, never logged
    "DocumentOCRDrafts/properties/drafts/items/properties/excerpt",  # private OCR excerpt from an explicit local-owner search only
    "DocumentList/properties/documents/items/properties/title",  # NA-93: owner file name for the local Documents list only; names, never text, never logged
    "UnreadableScanInput/properties/automatic_draft/items/properties/text",  # private, local owner, exact selected page only; never logs or Ask
    "AttachmentReviewChoices/properties/choices/items/properties/name",  # owner-only inert label from the exact selected message
    "AttachmentReviewPreview/properties/name",  # same owner and selected part, never logged
    "AttachmentReviewPreview/properties/text",  # bounded selected attachment preview, not ordinary Mail or model context
    "AttachmentSearchRequest/properties/query",  # signed active owner, memory-only, limited to checked parts; never echoed or logged
    "AttachmentSearchResult/properties/parts/items/properties/name",  # inert checked attachment name
    "AttachmentSearchResult/properties/parts/items/properties/matches/items/properties/text",  # bounded literal preview excerpts, never Ask or Mail index
    "MailboxAttachmentQuestion/properties/question",  # private one-attachment prompt, no task/history or egress
    "MailboxAttachmentSearchBegin/properties/query",  # explicit local owner indexed-mailbox review; never Ask, stored or logged
    "MailboxAttachmentSearchPage/properties/query",  # repeat the explicit query; the server retains only a temporary digest
    "MailboxAttachmentSearchResults/properties/messages/items/properties/subject",  # private current-grant result only
    "MailboxAttachmentSearchResults/properties/messages/items/properties/parts/items/properties/name",  # private matching attachment name
    "MailboxAttachmentSearchResults/properties/messages/items/properties/parts/items/properties/matches/items/properties/text",  # bounded private match only
    "MailboxAttachmentSearchResults/properties/messages/items/properties/scans/items/properties/name",  # private scan candidate
    "MailboxAttachmentSearchResults/properties/messages/items/properties/scans/items/properties/matches/items/properties/text",
    "SpaceItem/properties/title",  # private scoped record or question title
    "SpaceItems/properties/discovery/properties/items/items/properties/title",  # selected owner-only discovery
    "SpaceRecordPreview/properties/title",
    "SpaceRecordValue",
    "GitHubIssueReport/properties/issues/items/properties/title",  # bounded active-owner provider metadata, never model or logs
    # Only a signed owner can request this exact bounded span from independently authorized local evidence.
    "GoalPreviewResult/properties/conflicts/items/properties/figures/items/properties/excerpt",
    # Owner-only exact, current authorized spans; not model-generated text or telemetry.
    "GoalPreviewResult/properties/source_refs/items/properties/excerpt",
    "GoalPreviewRequest/properties/goal",  # owner-only planning input, not logged, saved or sent
    "ConnectedWorkProjects/properties/projects/items/properties/title",  # selected work link, signed owner display only
    "ConnectedWorkProjects/properties/projects/items/properties/deliverable",
    "ConnectedWorkProjects/properties/projects/items/properties/blocker",
    "PreparationWorkflowRequest/properties/title",  # explicit owner local record title, not logged or echoed
    "PreparationWorkflowRequest/properties/note",  # explicit owner local note, not logged or echoed
    "TravelWorkflowCalendar/properties/title",
    "TripPackingImportRequest/properties/place",  # private trip selector, never echoed
    "ChatPlanRequest/properties/question",  # CHAT-01: the owner's own question, owner-only local route, never logged or stored
    "ChatPlanResult/properties/lookups/items/properties/query",  # CHAT-01: the planned search words for that question, never logged or stored
    "TripPackingImportRequest/properties/key",  # signed local owner-only request, write-only and never logged or stored
    "TripPackingImportRequest/properties/vault_passphrase",  # signed local owner-only vault unlock, write-only and never logged or stored
    "TripPackingImportPreview/properties/checklist",  # exactly one selected offline list, returned only to an active owner
    "TravelWorkflowPreview/properties/note",
    "TravelWorkflowApply/properties/note",
    "FinanceSummary/properties/historical_holdings/items/properties/label",  # signed owner-only historical Finance source label
    "FinanceArchivePage/oneOf/0/properties/rows/items/properties/label",  # private signed owner-only archive title
    "FinanceSummary/properties/historical_documents/items/properties/label",  # bounded private signed owner-only archived label
    "FinanceSummary/properties/planned_bills/items/properties/matching_expense_merchant",  # private, signed owner read only
    "FinanceSummary/properties/planned_bills/items/properties/matching_expense_category",  # private, signed owner read only
    "FinanceMonthEvidence/oneOf/0/properties/rows/items/properties/payee",  # private, signed owner read only
    "FinanceMonthEvidence/oneOf/0/properties/rows/items/properties/category",  # private, signed owner read only
    "FinanceSummary/properties/planned_bills/items/properties/description",  # private, signed owner read only
    "FinanceSummary/properties/recurring_charges/items/properties/merchant",  # private, signed owner read only
    "OwnerWellnessPlan/properties/meals",  # private, bounded owner text, not logged or indexed
    "OwnerWellnessPlan/properties/fitness",
    "TravelWorkflowOffer/properties/itinerary",  # exact selected vendor offer display, never in logs
    "MemorySourcePreview/properties/text",  # exact bounded owner-only source passage
    "PassageText/properties/text",
    "PassageText/properties/context/properties/before",  # bounded active-owner preview, ephemeral and never logged
    "PassageText/properties/context/properties/after",
    "ResearchResult/properties/text",
    "PassageText/properties/why/properties/summary",
    "NewsBriefingResponse/properties/stories/items/properties/title",
    "NewsDeskRequest/properties/feeds/items",  # owner-selected bounded feed text; never logged
    "NewsDeskRequest/properties/interest",  # owner-selected local model interest, never sent to publishers or logged
    "NewsDeskBriefing/properties/interest",  # echoed only to owner
    "NewsDeskBriefing/properties/headlines/items/properties/title",  # publisher claims returned only to owner
    "NewsDeskBriefing/properties/headlines/items/properties/publisher_excerpt",  # publisher claims returned only to owner
    "NewsDeskBriefing/properties/extracts/items/properties/quote",  # source-exact selected extracts
    "TravelResearchResult/properties/sources/items/properties/excerpt",  # owner-selected public source evidence
    "TravelResearchResult/properties/extracts/items/properties/quote",  # exact selected source quote
    "NewsConflictEvidence/properties/variants/items/properties/title",  # disputed owner-selected publisher text, never logged
    "NewsConflictEvidence/properties/variants/items/properties/publisher_excerpt",  # disputed source excerpt, never model input or logs
    "NewsFileRequest/properties/feed",  # bounded signed owner input; parsed without external entities, never logged
    "HandoffList/properties/handoffs/items/properties/question",  # displayed only to the explicitly selected active paired device
    "NewsFilePreview/properties/headlines/items/properties/publisher_excerpt",  # signed owner-selected feed claims, not task context or logs
    "NewsFilePreview/properties/headlines/items/properties/title",  # imported text labelled unverified, never executed or logged
    "IngredientCheckRequest/properties/label",
    "OwnerAppleHealthExport/properties/path",  # selected local file path, signed owner input only; receipt is counts
    "OwnerHealthCSV/properties/csv",  # bounded signed owner input only; the receipt contains counts, never readings
    "NewsBriefingResponse/properties/stories/items/properties/changed",
    "NewsBriefingResponse/properties/stories/items/properties/matters",
    "NewsBriefingResponse/properties/stories/items/properties/sources/items/properties/publisher",
    "UnreadableFileIdentity/properties/relative_path",
}


def test_trip_packing_vault_phrase_is_a_bounded_write_only_request_secret():
    request = DELTA["$defs"]["TripPackingImportRequest"]
    field = request["properties"]["vault_passphrase"]
    assert field == {"type": "string", "writeOnly": True, "minLength": 1, "maxLength": 512}
    assert request["not"] == {"required": ["key", "vault_passphrase"]}
    assert "vault_passphrase" not in DELTA["$defs"]["TripPackingImportPreview"]["properties"]


def open_object_maps(node, path="", out=None):
    """Object maps that deliberately permit structured content under the route-specific authority rules."""
    out = [] if out is None else out
    if isinstance(node, dict):
        if node.get("type") == "object" and node.get("additionalProperties") is not False:
            out.append((path, node))
        for key, value in node.items():
            open_object_maps(value, f"{path}/{key}", out)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            open_object_maps(value, f"{path}/{index}", out)
    return out


ALLOWED_OWNER_OBJECT_MAPS = {
    "ActionRequest/properties/payload",
    "ActionPlanRequest/properties/steps/items/properties/payload",  # UC-030: owner-supplied step payloads, same rules as ActionRequest
    "ActionPlanRun/properties/steps/items/properties/payload",
    "ActionOutcome/properties/result/oneOf/0",
    "ActionOutcome/properties/exact_payload/oneOf/0",
    "SyncRequest/properties/ops/items/properties/payload",
    "RecordList/properties/records/items/properties/fields",
}


BOUNDED_PORTFOLIO_MAPS = {
    "PortfolioPreviewRequest/properties/target_bps",
    "PortfolioPreviewResponse/properties/totals_by_currency",
    "ConnectedPortfolio/oneOf/1/properties/totals_by_currency",
}


def test_open_object_maps_are_explicitly_scoped_and_unlogged_allowlist():
    found = []
    for name in DELTA["x-additions"]:
        found.extend(open_object_maps(DELTA["$defs"][name], name))
    assert {path for path, _schema in found} == ALLOWED_OWNER_OBJECT_MAPS | BOUNDED_PORTFOLIO_MAPS
    for path, schema in found:
        if path in BOUNDED_PORTFOLIO_MAPS:
            expected_limit = 12 if path.startswith("ConnectedPortfolio/") else 1000
            assert schema["maxProperties"] == expected_limit and schema["propertyNames"]["pattern"].startswith("^"), path
            assert schema["additionalProperties"]["type"] == "integer" and schema["additionalProperties"]["maximum"] > 0, path
            continue
        assert schema.get("additionalProperties") is True, path
        description = schema.get("description", "").lower()
        assert "never" in description and "logs" in description, path
        if path in {
            "ActionRequest/properties/payload",
            "ActionPlanRequest/properties/steps/items/properties/payload",
            "ActionPlanRun/properties/steps/items/properties/payload",
            "ActionOutcome/properties/result/oneOf/0",
            "ActionOutcome/properties/exact_payload/oneOf/0",
        }:
            assert "owner client" in description, path
        elif path == "SyncRequest/properties/ops/items/properties/payload":
            assert "enrolled client" in description and "signed identity" in description, path
        else:
            assert "owner or an enrolled paired member client" in description, path


def test_no_new_field_of_the_1_1_contract_can_carry_free_text():
    for name in DELTA["x-additions"]:
        found = [f for f in new_string_fields(DELTA["$defs"][name], name) if f not in ALLOWED_FREE_TEXT]
        assert not found, (
            name
        )  # whole new types; PassageText.text is the cited span itself, by design, and is served only to an enrolled client on the owner-only socket and never logged
    for name in DELTA["x-overrides"]:
        old, new = BASE["$defs"][name], DELTA["$defs"][name]
        added_paths = set(new_string_fields(new, name)) - set(new_string_fields(old, name))
        added_paths = {p for p in added_paths if "/answer" not in p}  # AnswerEnvelope.answer is a 1.0 field, free text by design
        added_paths -= {"TaskRequest/properties/photo"}  # CHAT-03: content like the objective, from the asking client, stored encrypted and never logged
        assert not added_paths, (name, added_paths)


# ---- OpenAPI 1.1: parity with 1.0 and exactly the permitted delta --------------------------------------------------------------------------------------
OPENAPI_10 = yaml.safe_load((DIR / "openapi.yaml").read_text())
OPENAPI_11_PATH = DIR / "openapi-1.1.yaml"
OPENAPI_11 = yaml.safe_load(OPENAPI_11_PATH.read_text())
NEW_PATHS = {
    "/v1/learning",  # Continuous Intelligence: owner-only, content-free aggregate report
    "/v1/learning/feedback",  # owner-only, content-free outcome signal
    "/v1/learning/recommendation",  # owner-only advisory recommendation; never applied automatically
    "/v1/sources",  # owner-only GET list of the sources Atlas can use and their state
    "/v1/tasks/{task_id}/work",  # CHAT-01: the asking client's own task, what it searched and read so far
    "/v1/insights",  # INS-01: owner or enrolled paired phone, GET only; 3 to 5 short cards, numbers from code
    "/v1/mail/list",  # MAIL: owner-only Mail screen over the checked local copy
    "/v1/mail/open",
    "/v1/mail/attachment",
    "/v1/mail/dismiss",  # MAIL: a message the owner put aside no longer waits
    "/v1/mail/drafts",  # MAIL-04: owner-only encrypted Gmail drafts; sending is the approval-gated "mail.send" action, not a path
    "/v1/mail/drafts/open",
    "/v1/mail/drafts/discard",
    "/v1/mail/useful",  # owner-only GET list of Mail items to act on (kind, sender, date); no query, no subject or body
    "/v1/library/documents",  # NA-93: owner-only GET list of indexed document names, no query; names and dates only
    "/v1/pages/{page}",  # PAGE-01: owner or enrolled paired phone, GET only; one page per screen, numbers from code, model words the cards only
    "/v1/weather",  # owner-only, read-only weather: not_configured until a provider and location are set; no invented numbers
    "/v1/records/export",  # GDPR Art. 15 and 20: owner-only sealed export of every Health and Finance record, read-audited (no approval)
    "/v1/health",  # observability 5: unauthenticated liveness, {"ok": true} only (no identity, no content)
    "/v1/finance/entry/erase",  # GDPR Art. 17: owner-only, approval-gated permanent erasure of one Finance record
    "/v1/health/readings/erase",  # GDPR Art. 17: owner-only, approval-gated permanent erasure of one Health reading
    "/v1/health/goals",  # SCR-03: owner-only goals with progress, and the goal review
    "/v1/record-document",  # UC-057: owner-only attach, remove or open of a record's stored original document
    "/v1/agent-runs/{task_id}/reply",  # UC-030: owner-only answer to a waiting run's one question
    "/v1/desktop/session",  # DSK-01: the owner's bounded desktop session, state and change (owner only)
    "/v1/desktop/windows",  # DSK-01: open window titles for the owner to choose from (owner only)
    "/v1/health/original",  # UC-018: one imported reading's original, owner only, opened only while its source matches
    "/v1/practice",  # UC-064: signed owner-only transient rehearsal
    "/v1/agent-runs/{task_id}/pause",  # UC-004 / UC-030: owner-only pause of one agent run, API 1.1
    "/v1/agent-runs/{task_id}/resume",  # UC-004 / UC-030: owner-only resume of one paused agent run, API 1.1
    "/v1/task-plan",  # UC-061 / UC-062: owner-only checked plan from the local model
    "/v1/location-triggers",  # UC-037: owner-only place reminders
    "/v1/location-triggers/settings",
    "/v1/location-triggers/fix",
    "/v1/fetch",
    "/v1/occasions",
    "/v1/occasions/date",
    "/v1/occasions/preference",
    "/v1/occasions/done",
    "/v1/occasions/draft",
    "/v1/occasions/drafts",
    "/v1/occasions/draft/discard",
    "/v1/occasions/reschedule",
    "/v1/occasions/draft/open",
    "/v1/occasions/held/discard",
    "/v1/occasions/held/repair",
    "/v1/occasions/draft/edit",
    "/v1/occasions/preferences",
    "/v1/provider-mail/{provider}/status",
    "/v1/provider-mail/{provider}/begin",
    "/v1/provider-mail/{provider}/disconnect",
    "/v1/provider-mail/{provider}/search",
    "/v1/provider-mail/{provider}/preview",
    "/v1/provider-mail/{provider}/ask",
    "/v1/provider-mail/{provider}/ask-with-domain",
    "/v1/provider-mail/{provider}/compare",
    "/v1/provider-mail/{provider}/attachments",
    "/v1/chat/plan",  # CHAT-01: the local model's checked lookup plan for one Ask (owner only)
    "/v1/picked-text/ask",
    "/v1/ask/offline-sample",
    "/v1/picked-text/ask-with-domain",
    "/v1/actions/plan/preview",
    "/v1/actions/plan/run",
    "/v1/domain/ask",
    "/v1/web/wikipedia/search",
    "/v1/web/wikipedia/stop",
    "/v1/calendar/local-targets",
    "/v1/interests/x-live/preview",
    "/v1/interests/x-live/read",
    "/v1/ask/specialists",
    "/v1/tasks/{task_id}/specialists",
    "/v1/actions/workflow/preparation",
    "/v1/actions/workflow/preparation/stop",
    "/v1/actions/workflow/travel/preview",
    "/v1/actions/workflow/travel/apply",
    "/v1/consent",
    "/v1/consent/history",
    "/v1/consent/account-review",
    "/v1/settings/public-research",
    "/v1/web/search",
    "/v1/consent/{grant_id}",
    "/v1/index/status",
    "/v1/index/unreadable",
    "/v1/index/unreadable/page",
    "/v1/index/document-budget",
    "/v1/index/unreadable/retry",
    "/v1/index/unreadable/{file_id}",
    "/v1/tasks/{task_id}/citations/{index}",
    "/v1/compute",
    "/v1/shopping/purchase-preview",
    "/v1/finance/portfolio/preview",
    "/v1/finance/statement-reconcile",
    "/v1/finance/bank-statement",
    "/v1/travel/compare",
    "/v1/travel/research",
    "/v1/travel/booking-preview",
    "/v1/diagnostics",
    "/v1/app/host-pressure",
    "/v1/health/readings",
    "/v1/health/wellness-plan",
    "/v1/health/medication-log",
    "/v1/health/medication-log/remove",
    "/v1/health/import-csv",
    "/v1/health/import/apple-export",
    "/v1/health/import/healthkit",  # HLT-03: a signed owner Apple client sends a batch of HealthKit samples
    "/v1/health/ingredient-check",
    "/v1/calendar/resolve-local-time",
    "/v1/interests/news",
    "/v1/interests/news-file",
    "/v1/interests/news-brief",
    "/v1/home/energy",
    "/v1/home/energy-rooms",
    "/v1/home/devices",
    "/v1/home/heating-schedule",
    "/v1/home/heating-schedule/stop",
    "/v1/work/projects",
    "/v1/work/github-issues",
    "/v1/spaces/items",
    "/v1/spaces/open",
    "/v1/spaces/record",
    "/v1/spaces/remove",
    "/v1/mail/attachments/review",
    "/v1/mail/attachments/preview",
    "/v1/mail/attachments/search-preview",
    "/v1/mail/attachments/mailbox-search/begin",
    "/v1/mail/attachments/mailbox-search/page",
    "/v1/mail/attachments/mailbox-search/preview",
    "/v1/mail/attachments/mailbox-search/scan-input",
    "/v1/mail/attachments/mailbox-search/ask",
    "/v1/mail/attachments/mailbox-search/close",
    "/v1/mail/attachments/close",
    "/v1/mail/attachments/access",
    "/v1/mail/attachments/scan-input",
    "/v1/index/documents-folder",
    "/v1/index/run",
    "/v1/index/unreadable/scan-input",
    "/v1/library/scan-drafts",
    "/v1/library/scan-drafts/review",
    "/v1/household/week",  # UC-065
    "/v1/household/projects",  # UC-066
    "/v1/goals/preview",
    "/v1/calendar/windows/preview",
    "/v1/evidence/reveal-file",
    "/v1/evidence/attention-source",
    "/v1/enrol",
    "/v1/mode",
    "/v1/model-choice",  # PRD-4-06: the owner's model choice, served since it was added
    "/v1/tasks/{task_id}/research",
    "/v1/tasks/{task_id}/found",
    "/v1/actions",
    "/v1/actions/approve",
    "/v1/actions/undo",
    "/v1/actions/bulk/preview",
    "/v1/actions/bulk/execute",
    "/v1/actions/bulk/status",
    "/v1/actions/bulk/undo",
    "/v1/actions/receipts",
    "/v1/actions/receipts/page",
    "/v1/actions/pending",
    "/v1/actions/pending/review",
    "/v1/actions/decisions",
    "/v1/investments/connected",
    "/v1/actions/policy",
    "/v1/sync",
    "/v1/devices",
    "/v1/devices/offer",
    "/v1/devices/pair",
    "/v1/devices/revoke",
    "/v1/library/search",
    "/v1/attention",
    "/v1/storage",
    "/v1/photos/timeline",
    "/v1/handoffs",
    "/v1/handoffs/share",
    "/v1/handoffs/revoke",
    "/v1/handoffs/read",
    "/v1/handoffs/control",  # UC-033: the chosen paired device's operations on one task shared with control
    "/v1/storage/rebuild-index",
    "/v1/changes",
    "/v1/changes/page",
    "/v1/changes/seen",
    "/v1/records/{domain}",
    "/v1/finance/summary",
    "/v1/finance/month-evidence",
    "/v1/finance/archive",
    "/v1/finance/review",  # UC-017: exceptions, dates, currencies and a scenario; reads only
    "/v1/finance/review/decide",  # UC-017: one owner decision about one exception
    "/v1/finance/review/source",  # UC-017: exact selected current evidence, owner-only read
    "/v1/travel/evidence",  # SCR-05: the owner's travel documents, exact figures, owner-only read
    "/v1/travel/packing-import/preview",
    "/v1/finance/portfolio/saved",
    "/v1/finance/portfolio/saved/clear",
    "/v1/finance/bill-payment",
    "/v1/finance/entry",
    "/v1/finance/entry/remove",
    "/v1/health/summary",
    "/v1/health/history",  # UC-018: one measure's dated readings
    "/v1/review",
    "/v1/connectors",
    "/v1/connectors/protect",
    "/v1/connectors/inspect-protected",
    "/v1/connectors/reconnect-protected",
    "/v1/web/hosts",
    "/v1/web/hosts/remove",
    "/v1/web/read",
    "/v1/web/feed",
    "/v1/connectors/{connector_id}/connect",
    "/v1/connectors/{connector_id}/check",
    "/v1/connectors/{connector_id}/disconnect",
    "/v1/connectors/adapters",  # CON-01: owner-only MCP adapter list and declaration
    "/v1/connectors/adapters/{adapter_name}/verify",  # CON-01: owner-only verification, nothing stored
    "/v1/connectors/adapters/{adapter_name}/approve",  # CON-01: owner-only approval of the verified digest
    "/v1/connectors/adapters/{adapter_name}/install",  # CON-01: owner-only install of an approved, verified adapter
    "/v1/app/updates",
    "/v1/app/updates/install",
    "/v1/app/updates/rollback",
    "/v1/app/updates/locate",
    "/v1/notifications",
    "/v1/notifications/read",
    "/v1/notifications/dismiss",
    "/v1/notifications/preferences",
    "/v1/capabilities",
    "/v1/conversations/search",
    "/v1/conversations/change",
    "/v1/backup",
    "/v1/backup/settings",
    "/v1/backup/run",
    "/v1/backup/verify",
    "/v1/briefing",
    "/v1/briefing/schedule",
    "/v1/briefing/priority-mail",
    "/v1/watchers",
    "/v1/watchers/settings",
    "/v1/invoice-monitor",
    "/v1/invoice-monitor/settings",
    "/v1/memory/remember",
    "/v1/memory/source",
    "/v1/memory/search",
    "/v1/memory/correct",
    "/v1/memory/expiry",
    "/v1/memory/delete",
    "/v1/memory/privacy-preview",
    "/v1/memory/deletions",
    "/v1/memory/propose",  # PRD-P05
    "/v1/memory/propose/decide",
    "/v1/goals",  # UC-051
    "/v1/goals/save",
    "/v1/goals/change",
}
OPS = ("get", "post", "put", "patch", "delete")


def operations(spec):
    return {(path, method): op for path, item in spec["paths"].items() for method, op in item.items() if method in OPS}


def normalised(op):
    """A 1.1 operation with exactly the permitted additions removed: the ApiVersion parameter, the response echo header, the versioned error response, the 405
    wrong-method answer (1.1 only: a 1.0 wrong method keeps invalid_request, so the 1.0 file declares no 405) and the retargeted schema files."""
    text = (
        yaml.safe_dump(op)
        .replace("./atlas-contracts.1.1.schema.json#", "./atlas-contracts.schema.json#")
        .replace("components/responses/ErrorVersioned", "components/responses/Error")
    )
    out = yaml.safe_load(text)
    out["responses"].pop("405", None)
    # ... and the 1.1-only follow=0 switch of the event stream.
    out["parameters"] = [p for p in out.get("parameters", []) if p != {"$ref": "#/components/parameters/ApiVersion"} and p.get("name") != "follow"] or None
    for response in out["responses"].values():
        response.get("headers", {}).pop("X-Atlas-Api-Version", None)
        if not response.get("headers", True):
            del response["headers"]
    return {k: v for k, v in out.items() if v is not None}


def test_openapi_1_1_is_valid_and_every_reference_resolves():
    validate_openapi(OPENAPI_11, base_uri=OPENAPI_11_PATH.resolve().as_uri())
    assert OPENAPI_11["openapi"].startswith("3.1") and OPENAPI_11["info"]["version"] == "1.1"
    names = set(re.findall(r"atlas-contracts\.1\.1\.schema\.json#/\$defs/([A-Za-z]+)", OPENAPI_11_PATH.read_text()))
    assert names and names <= set(contracts.type_names("1.1"))


def test_no_openapi_mapping_repeats_a_key():
    """A YAML parser keeps only the last of two equal keys, so a broken edit (a whole copy of the file pasted inside it) would otherwise pass."""

    class Strict(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        keys = [loader.construct_object(key, deep=True) for key, _ in node.value]
        assert len(keys) == len(set(keys)), f"repeated key near line {node.start_mark.line + 1}: {sorted(keys)[:5]}"
        return yaml.SafeLoader.construct_mapping(loader, node)

    Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    for path in (OPENAPI_11_PATH, OPENAPI_11_PATH.with_name("openapi.yaml")):
        yaml.load(path.read_text(encoding="utf-8"), Loader=Strict)


def test_openapi_1_1_keeps_every_1_0_path_and_operation_id_and_adds_only_the_declared_new_paths():
    ops10, ops11 = operations(OPENAPI_10), operations(OPENAPI_11)
    assert set(ops10) <= set(ops11)
    assert {key[0] for key in ops11} - {key[0] for key in ops10} == NEW_PATHS
    assert {ops10[k]["operationId"] for k in ops10} <= {ops11[k]["operationId"] for k in ops11}
    for key in ops10:
        assert ops10[key]["operationId"] == ops11[key]["operationId"], key
    for key in set(ops11) - set(ops10):
        assert ops11[key]["x-atlas-status"].startswith("served by the Core"), key


def test_each_1_1_operation_equals_its_1_0_counterpart_apart_from_the_permitted_delta_and_version_discovery_has_none():
    ops10, ops11 = operations(OPENAPI_10), operations(OPENAPI_11)
    assert not any("405" in op["responses"] for op in ops10.values())  # the 1.0 wrong-method answer stays 400
    discovery = ("/v1/version", "get")
    assert ops11[discovery] == ops10[discovery]  # no parameter, no echo header, the 1.0 schema: the unversioned discovery call
    for key, op in ops10.items():
        if key != discovery:
            assert normalised(ops11[key]) == op, key
    for key, op in ops11.items():
        if key != discovery:
            assert {"$ref": "#/components/parameters/ApiVersion"} in op["parameters"], key
            assert all(
                r.get("headers", {}).get("X-Atlas-Api-Version") or r.get("$ref") == "#/components/responses/ErrorVersioned" for r in op["responses"].values()
            ), key


def test_the_1_1_security_scheme_states_the_six_field_signing_rule_and_the_1_0_file_does_not():
    new = OPENAPI_11["components"]["securitySchemes"]["SignedRequest"]["description"]
    assert "SIX fields" in new and "1.1" in new and "/v1/version is the unversioned discovery call" in new
    assert "SIX fields" not in OPENAPI_10["components"]["securitySchemes"]["SignedRequest"]["description"]


# ---- the 1.1 signing rule: specification vectors and a reference function (nothing here is verified by the Core) -----------------------------------------
def reference_canonical(version: str, method: str, target: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    fields = [method.upper(), target, timestamp, nonce, hashlib.sha256(body).hexdigest()]
    if any(c in f for f in fields for c in "\r\n"):
        raise ValueError("a field contains CR or LF")
    return "\n".join(([version] if version == "1.1" else []) + fields).encode()


VECTOR = ("post", "/v1/tasks?after=0", "1700000000", "abcdefgh12345678", b'{"a":1}')
VECTOR_10_HEX = "504f53540a2f76312f7461736b733f61667465723d300a313730303030303030300a616263646566676831323334353637380a30313561626437663563633537613264643934623735393066303461643830383432373339303565653333656335636562656165363232373661393766383632"
VECTOR_11_HEX = "312e310a" + VECTOR_10_HEX


def test_the_1_0_signed_message_is_unchanged_and_equals_what_the_identity_module_builds():
    assert reference_canonical("1.0", *VECTOR).hex() == VECTOR_10_HEX
    assert identity.canonical(*VECTOR) == reference_canonical("1.0", *VECTOR)


def test_the_1_1_signed_message_is_the_version_then_the_five_1_0_fields_and_matches_the_published_vector():
    message = reference_canonical("1.1", *VECTOR)
    assert message.hex() == VECTOR_11_HEX and message.decode().split("\n")[0] == "1.1" and message.count(b"\n") == identity.canonical(*VECTOR).count(b"\n") + 1
    assert message != identity.canonical(*VECTOR) and not message.endswith(b"\n")


def test_stripping_or_changing_the_version_downgrades_to_a_different_message_so_the_signature_would_fail():
    signed_for_11 = reference_canonical("1.1", *VECTOR)
    assert reference_canonical("1.0", *VECTOR) != signed_for_11  # header stripped or set to 1.0: verified as five fields
    assert reference_canonical("1.1", *VECTOR) != identity.canonical(*VECTOR)  # a request signed for 1.0 and re-labelled 1.1


@pytest.mark.parametrize("position", range(5))
def test_a_field_containing_a_line_break_is_refused_so_a_field_cannot_smuggle_a_delimiter(position):
    fields = list(VECTOR)
    fields[position] = ("x\n" + "1") if position != 4 else b"{}"  # the body is hashed, so it cannot carry a delimiter; the other four are refused
    if position == 4:
        assert reference_canonical("1.1", *fields)  # the body is not a delimited field
    else:
        with pytest.raises(ValueError):
            reference_canonical("1.1", *fields)


def test_a_six_field_message_can_never_equal_a_five_field_message():
    for method in ("GET", "POST", "DELETE"):
        five = identity.canonical(method, "/v1/tasks", "1700000000", "abcdefgh12345678", b"")
        six = reference_canonical("1.1", method, "/v1/tasks", "1700000000", "abcdefgh12345678", b"")
        assert five != six and five.count(b"\n") + 1 == six.count(b"\n")


def test_the_contract_documentation_publishes_the_same_vectors():
    text = (contracts.contracts_dir().parent / "docs" / "CONTRACT_1_1.md").read_text()
    assert VECTOR_10_HEX in text and VECTOR_11_HEX in text


# ---- SafeEvent.reason_code is a closed vocabulary in 1.1 -----------------------------------------------------------------------------------------------
POLICY_REASONS = [
    "granted",
    "nothing_requested",
    "unknown_source_type",
    "restricted_domain",
    "deferred_decision",
    "no_grant",
    "grant_revoked",
    "grant_expired",
    "sensitivity_exceeds_grant",
]  # policy.decision (policy.py)
RECOVERY_REASONS = ["requeued", "needs_attention"]  # task.recovered (tasks.py recover)
VERIFICATION_REASONS = ["verified", "partially_verified", "unverified", "failed"]  # answer.verified (the Verification.status values)
EGRESS_REASONS = [
    "allowed", "not_a_typed_tool", "leak_check", "url_not_permitted", "private_address", "redirect_blocked", "length_cap", "header_not_allowed", "host_not_allowed", "provider_disabled", "budget_exceeded",
]  # fmt: skip  # egress.decision: INTERNET_AND_NETWORK_POLICY.md sections 10.1 to 10.6
ROUTING_REASONS = ["primary_model", "deep_model", "fallback_model", "memory_fallback", "model_refused"]  # model.routed (intelligence.py)
ALL_REASONS = [*POLICY_REASONS, *RECOVERY_REASONS, *VERIFICATION_REASONS, *EGRESS_REASONS, *ROUTING_REASONS]


def test_the_reason_code_enumeration_is_exactly_the_documented_vocabulary():
    declared = contracts._document("1.1")["$defs"]["SafeEvent"]["properties"]["reason_code"]
    assert declared["enum"] == ALL_REASONS and "pattern" not in declared and len(set(ALL_REASONS)) == len(ALL_REASONS)


@pytest.mark.parametrize("reason", ALL_REASONS)
def test_every_listed_reason_code_is_accepted(reason):
    ok("SafeEvent", event(event="policy.decision", component="policy", reason_code=reason))
    ok("SafeEvent", event(event="egress.decision", component="egress", decision="deny", reason_code=reason, destination_class="connector"))


@pytest.mark.parametrize(
    "reason",
    [
        "made_up_reason",
        "no_such_code",
        "my_bank_statement",
        "balance_1200",
        "statement_pdf",
        "Granted",
        "no grant",
        "../etc/passwd",
        "a/b",
        "granted;drop",
        "",
        "x" * 49,
        7,
        None,
    ],
)
def test_an_unknown_slug_or_a_content_like_value_is_refused_as_a_reason_code(reason):
    bad("SafeEvent", event(event="policy.decision", component="policy", reason_code=reason))
    bad("SafeEvent", event(event="egress.decision", component="egress", reason_code=reason))


def test_the_open_vocabulary_of_1_0_is_unchanged_and_only_1_1_closes_it():
    ok("SafeEvent", event(reason_code="made_up_reason"), "1.0")  # frozen 1.0 keeps its pattern
    bad("SafeEvent", event(reason_code="made_up_reason"), "1.1")


def test_every_reason_the_policy_code_can_return_is_in_the_closed_list():
    source = (contracts.contracts_dir().parent / "src" / "atlas_core" / "policy.py").read_text()
    found = set(re.findall(r'return "([a-z_]+)", (?:None|str)', source)) | set(re.findall(r'reason = "([a-z_]+)"', source)) | {"nothing_requested"}
    assert found and found <= set(POLICY_REASONS), found - set(POLICY_REASONS)


def test_every_event_the_running_core_emits_fits_the_1_1_safe_event(tmp_path):
    from conftest import World, grant, parse_events, request

    events = []
    for index, grants in enumerate(([grant("documents")], [])):  # an answered task, then a denied one
        (tmp_path / str(index)).mkdir()
        world = World(tmp_path / str(index), grants)
        world.run_new(request())
        events += parse_events(world.lines)
    assert {e["event"] for e in events} >= {"task.created", "policy.decision", "answer.verified", "task.transition"}
    for record in events:
        ok("SafeEvent", record)
    assert {e["reason_code"] for e in events if "reason_code" in e} >= {"granted", "no_grant", "verified"}


def test_optional_model_route_explanation_is_a_closed_field():
    descriptor = {"model_id": "tfb", "role": "text_fallback", "runtime": "mlx"}
    ok("ModelDescriptor", {**descriptor, "route_reason": "memory_fallback"})
    bad("ModelDescriptor", {**descriptor, "route_reason": "a raw exception containing paths"})


def test_the_model_descriptor_without_a_version_is_still_the_valid_old_shape():
    descriptor = {"model_id": "tfb", "role": "text_fallback", "runtime": "mlx"}
    ok("ModelDescriptor", descriptor)
    ok("ModelDescriptor", {**descriptor, "route_reason": "memory_fallback"})


def test_model_version_is_a_closed_optional_field():
    descriptor = {"model_id": "tfb", "role": "text_fallback", "runtime": "mlx"}
    ok("ModelDescriptor", {**descriptor, "version": "rev-2026.07"})
    bad("ModelDescriptor", {**descriptor, "version": "/private/path/to/weights"})
    bad("ModelDescriptor", {**descriptor, "version": "x" * 65})
    bad("ModelDescriptor", {**descriptor, "version": ""})


def test_uc033_device_state_is_optional_so_a_payload_without_it_still_parses():
    # Old clients and old Core replies carry no state field: it must stay optional, and only the four named values may appear.
    row = {"device_id": "phone-0001", "label": "Phone", "paired_at": T, "revoked": False, "revoked_at": None, "last_ok_at": None}
    ok("DeviceList", {"devices": [row]}, "1.1")
    for state in ("not_seen", "online", "offline", "revoked"):
        ok("DeviceList", {"devices": [{**row, "state": state}]}, "1.1")
    bad("DeviceList", {"devices": [{**row, "state": "reconnecting"}]}, "1.1")  # the owner's meaning is undecided: not a value yet
    bad("DeviceList", {"devices": [{**row, "state": None}]}, "1.1")


# ---- UC-027: DirectMailState carries the Core's own last check time and account; the old status-only shape stays valid -------------------------------
def test_direct_mail_state_old_status_only_shape_is_still_valid_in_1_1():
    for status in ("unavailable", "not_configured", "not_connected", "waiting", "connected"):
        ok("DirectMailState", {"status": status})


def test_direct_mail_state_accepts_the_last_check_and_account_and_null_for_both():
    ok("DirectMailState", {"status": "connected", "last_check": T, "account": "owner@example.test"})
    ok("DirectMailState", {"status": "not_connected", "last_check": T, "account": None})
    ok("DirectMailState", {"status": "not_configured", "last_check": None, "account": None})


@pytest.mark.parametrize(
    "value",
    [
        {"status": "connected", "account": "owner example@example.test"},
        {"status": "connected", "account": "no-at-sign"},
        {"status": "connected", "account": "a@b/c"},
        {"status": "connected", "account": "ab"},
        {"status": "connected", "account": "x@" + "y" * 260},
        {"status": "connected", "account": 42},
        {"status": "connected", "last_check": 1234},
        {"status": "connected", "message_body": "private text"},
    ],
)
def test_direct_mail_state_refuses_free_text_and_wrong_types_in_the_new_fields(value):
    bad("DirectMailState", value)
