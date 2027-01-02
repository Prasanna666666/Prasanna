"""Chat evaluation set v5 (evals/chat_set_v5.json). The set is pinned by SHA-256 so it cannot change silently. Each case runs through the
chat world with a scripted planner and must end in the stated state with the stated queries."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "tests")
from test_planner import _run, _world

from atlas_core.gate import ModelUnavailable

SET = Path(__file__).resolve().parents[1] / "evals" / "chat_set_v5.json"
PINNED_SHA256 = "9b301d64c510e7a67e885d25986a9937d55b8c27b8d73c96b132c4a50cffdac9"
DATA = json.loads(SET.read_text(encoding="utf-8"))


def test_the_set_is_pinned():
    assert hashlib.sha256(SET.read_bytes()).hexdigest() == PINNED_SHA256


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["id"] for c in DATA["cases"]])
def test_chat_case(case, tmp_path):
    plan = case["plan"]
    if plan is None:
        reply = ModelUnavailable
    elif isinstance(plan, str):
        reply = plan
    else:
        reply = json.dumps(plan)
    world, core, _, searched = _world(tmp_path, reply)
    try:
        record = _run(world, core)
        assert record["state"] == case["expect"]["state"]
        expected = case["expect"]["queries"]
        outside = set(case["expect"].get("no_source_outside", []))
        if outside:
            assert {source for source, _ in searched} <= outside  # injected text cannot reach a source the owner did not permit
        if expected == "planned":
            assert any(query != case["question"].lower() for _, query in searched)  # an accepted plan changed at least one query
        else:
            # "own_words": no readable plan, so the owner's exact question is looked up in the permitted sources and nothing else is sent.
            # Any other value: the model chose no source, and nothing is read.
            if expected == "own_words":
                assert searched and {query for _, query in searched} == {case["question"].lower()}
            else:
                assert searched == []
    finally:
        world.close()


ANSWER_CASES = DATA["answer_cases"]


@pytest.mark.parametrize("case", ANSWER_CASES, ids=[c["id"] for c in ANSWER_CASES])
def test_answer_case(case):
    from conftest import DOC_PAGE1
    from test_evidence_answer import DOC, PAGE1, STORE, evidence

    from atlas_core.answer import AnswerInput, build_envelope

    citations = [{"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}] if case["cite"] else []
    retrieved = [c["evidence"] for c in citations]
    envelope = build_envelope(AnswerInput("task0001", case["draft"], citations, ["documents"], case["denied"], retrieved), STORE)
    expect = case["expect"]
    if "status" in expect:
        assert envelope["verification"]["status"] == expect["status"]
    if "figures_unproven" in expect:
        assert envelope["verification"]["unproven_figures"] == expect["figures_unproven"]
    if expect.get("shown_as_written"):
        assert envelope["answer"] == case["draft"]
    if "limitation" in expect:
        if expect["limitation"] is None:
            assert "source_type_not_searched" not in envelope["limitations"]
        else:
            assert expect["limitation"] in envelope["limitations"]
    if "not_searched" in expect:
        assert [item["source_type"] for item in envelope["not_searched"]] == expect["not_searched"]
