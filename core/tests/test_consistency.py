"""Consistency: each chat evaluation case (evals/chat_set_v5.json) run several times from the same input must give the same searches, state and
answer. With a scripted model this checks the pipeline is deterministic; with the owner's installed model the same test measures its consistency
once it is wired in. It does not judge whether an answer is correct."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "tests")
from test_ask_workforce import _call
from test_planner import _run, _world

from atlas_core.gate import ModelUnavailable

SET = Path(__file__).resolve().parents[1] / "evals" / "chat_set_v5.json"
DATA = json.loads(SET.read_text(encoding="utf-8"))
RUNS = 3


def _fingerprint(case, root: Path) -> dict:
    plan = case["plan"]
    reply = ModelUnavailable if plan is None else (plan if isinstance(plan, str) else json.dumps(plan))
    root.mkdir(parents=True, exist_ok=True)
    world, core, _, searched = _world(root, reply)
    try:
        record = _run(world, core)
        answer = None
        if record["state"] == "completed":
            answer = _call(world, core, "GET", f"/v1/tasks/{record['task_id']}/answer")[1]
        return {
            "state": record["state"],
            "searched": sorted(searched),
            "answer": answer.get("answer") if answer else None,
            "citations": [c.get("source_type") for c in (answer or {}).get("citations", [])],
        }
    finally:
        world.close()


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["id"] for c in DATA["cases"]])
def test_repeated_runs_of_a_case_agree(case, tmp_path):
    runs = [_fingerprint(case, tmp_path / f"run{i}") for i in range(RUNS)]
    assert all(run == runs[0] for run in runs), f"case {case['id']} gave different results across {RUNS} runs"
