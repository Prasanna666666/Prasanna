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
PINNED_SHA256 = "e462e18567d7e57e174ba416fa1c728a4d12023940e387129e6ea11d0a92c20d"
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
        expected = "planned" if case["expect"]["queries"] == "planned" else "question"
        outside = set(case["expect"].get("no_source_outside", []))
        if outside:
            assert {source for source, _ in searched} <= outside  # injected text cannot reach a source the owner did not permit
        if expected == "planned":
            assert any(query != case["question"].lower() for _, query in searched)  # an accepted plan changed at least one query
        else:
            assert sorted(searched) == sorted((s, case["question"].lower()) for s in ("documents", "notes"))  # _run asks it in lower case
    finally:
        world.close()
