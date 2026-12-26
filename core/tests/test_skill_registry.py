"""The skills the model may call: a call runs only if it names a skill in the verified bundle with exactly its declared arguments, each
passing its type check. Each refusal is tested by its code; nothing is run for a refused call."""

import json

import pytest

from atlas_core import skill_registry as reg
from atlas_core import skills

BUNDLE = skills.load()
GOOD = {
    "search-sources": {"query": "boiler repair"},
    "read-passage": {"task_id": "abcdef1234567890", "index": 2},
    "compute-total": {"month": "2026-10", "kind": "expense"},
}


def _text(skill, args):
    return "Let me check. " + json.dumps({"skill": skill, "args": args})


@pytest.mark.parametrize("skill", sorted(GOOD))
def test_a_valid_call_is_parsed_with_its_arguments(skill):
    call = reg.parse(_text(skill, GOOD[skill]), BUNDLE)
    assert call == reg.Call(skill, GOOD[skill])


@pytest.mark.parametrize(
    "text,code",
    [
        ("I will just answer.", "no_call"),
        ("{not json}", "no_call"),
        (json.dumps({"skill": "search-sources"}), "no_call"),  # missing args
        (json.dumps({"skill": "delete-everything", "args": {}}), "unknown_skill"),
        (json.dumps({"skill": ["search-sources"], "args": {"query": "x"}}), "unknown_skill"),
        (json.dumps({"skill": "search-sources", "args": {"query": "x", "extra": 1}}), "bad_arguments"),
        (json.dumps({"skill": "search-sources", "args": {}}), "bad_arguments"),
        (json.dumps({"skill": "search-sources", "args": {"query": ""}}), "bad_argument"),
        (json.dumps({"skill": "search-sources", "args": {"query": "a\nb"}}), "bad_argument"),
        (json.dumps({"skill": "search-sources", "args": {"query": "x" * 301}}), "bad_argument"),
        (json.dumps({"skill": "read-passage", "args": {"task_id": "../../etc", "index": 1}}), "bad_argument"),
        (json.dumps({"skill": "read-passage", "args": {"task_id": "abcdef1234567890", "index": True}}), "bad_argument"),
        (json.dumps({"skill": "read-passage", "args": {"task_id": "abcdef1234567890", "index": 10000}}), "bad_argument"),
        (json.dumps({"skill": "compute-total", "args": {"month": "2026-13", "kind": "expense"}}), "bad_argument"),
        (json.dumps({"skill": "compute-total", "args": {"month": "2026-10", "kind": "transfer"}}), "bad_argument"),
    ],
)
def test_a_refused_call_names_the_first_failed_check(text, code):
    with pytest.raises(reg.CallRefused) as refused:
        reg.parse(text, BUNDLE)
    assert refused.value.code == code


def test_a_refusal_never_contains_the_models_text():
    with pytest.raises(reg.CallRefused) as refused:
        reg.parse(json.dumps({"skill": "search-sources", "args": {"query": "secret-owner-words\x00"}}), BUNDLE)
    assert "secret-owner-words" not in str(refused.value)


def test_dispatch_runs_only_a_skill_that_has_a_handler():
    ran = []
    handlers = {"search-sources": lambda args: ran.append(args) or ["passage"]}
    call = reg.parse(_text("search-sources", GOOD["search-sources"]), BUNDLE)
    assert reg.dispatch(call, handlers) == ["passage"] and ran == [GOOD["search-sources"]]
    other = reg.parse(_text("compute-total", GOOD["compute-total"]), BUNDLE)
    with pytest.raises(reg.CallRefused) as refused:
        reg.dispatch(other, handlers)
    assert refused.value.code == "not_wired"


def test_every_declared_argument_has_a_known_type():
    for doc in BUNDLE.skills:
        for kind in reg.declared(doc).values():
            assert kind in {"text", "id", "integer", "month"} or set(kind.split("|")) <= {"expense", "income"}, (doc.name, kind)
