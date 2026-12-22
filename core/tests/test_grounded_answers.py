"""Grounded-answer cases (synthetic data only). Each case gives one document with one stated figure and one question. The scripted answer quotes
the figure from the document. The test checks the pipeline: the figure is in the answer, cited from a passage the Core retrieved, and no figure
is unproven. It does not test the owner's model; it tests that the Core's citation and figure checks hold across question types."""

import json
import sys

import pytest

sys.path.insert(0, "tests")
from test_ask_workforce import DomainWorld, _call, request

CASES = [
    {"id": "rent", "doc": "The rent payment is 412.30 EUR.", "question": "what is the rent payment", "figure": "412.30", "quote": "412.30 EUR"},
    {
        "id": "invoice-total",
        "doc": "Invoice 4471 total due: 88.00 GBP.",
        "question": "what is the total due on invoice 4471",
        "figure": "88.00",
        "quote": "88.00 GBP",
    },
    {"id": "deposit", "doc": "The deposit held is 950.00 EUR.", "question": "how much deposit is held", "figure": "950.00", "quote": "950.00 EUR"},
    {
        "id": "meter",
        "doc": "Meter reading on 3 October: 10482.6 kWh.",
        "question": "what was the meter reading on 3 October",
        "figure": "10482.6",
        "quote": "10482.6 kWh",
    },
    {"id": "fee", "doc": "Late fee charged: 25.00 GBP per month.", "question": "what is the late fee", "figure": "25.00", "quote": "25.00 GBP"},
]


def _case(tmp_path, case):
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    (world.docs / f"{case['id']}.txt").write_text(case["doc"])
    core = world.build()
    world.enable(core, "documents")
    core.indexes["documents"].scan()
    core.indexes["documents"].run(10)
    world.runtime.scripts[case["id"]] = {"mode": "honest", "answer": f"{case['figure']} ({case['quote']}).", "quote": case["quote"], "lang": "en"}
    world.runtime.current = case["id"]
    return world, core


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_a_figure_from_the_document_is_answered_cited_and_proven(case, tmp_path):
    world, core = _case(tmp_path, case)
    try:
        body = json.dumps(request(["documents"], objective=case["question"])).encode()
        _, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        record = core.service.run(created["task_id"])
        assert record["state"] == "completed"
        _, envelope = _call(world, core, "GET", f"/v1/tasks/{record['task_id']}/answer")
        assert case["figure"] in envelope["answer"]
        assert envelope["citations"], "the figure must be cited"
        assert envelope["verification"]["citation_failures"] == []
    finally:
        world.close()
