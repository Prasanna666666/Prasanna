"""PRD-Q09 / UC-L26 at service level: a specialist search that reaches its result limit is reported as partial work, not as complete."""

import json
import sys

sys.path.insert(0, "tests")
from test_ask_workforce import DomainWorld, _call, request


def test_a_capped_specialist_search_is_reported_partial_to_the_owner(tmp_path):
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    for i in range(3):
        (world.docs / f"rent{i}.txt").write_text(f"The rent payment {i} is 412.30 EUR.")
    core = world.build()
    world.enable(core, "documents", "notes")
    for source in ("documents", "notes"):
        core.indexes[source].scan()
        core.indexes[source].run(10)
    core.service._d.retriever.result_limit = 1  # every search returns its full limit, so more may exist
    world.runtime.scripts["rent"] = {"mode": "honest", "answer": "Rent payment: 412.30 EUR.", "quote": "412.30", "lang": "en"}
    world.runtime.current = "rent"
    body = json.dumps(request(["documents", "notes"], objective="rent")).encode()
    status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
    assert status == 201
    core.service.run(created["task_id"])
    status, answer = _call(world, core, "GET", f"/v1/tasks/{created['task_id']}/answer")
    assert status == 200
    documents = next(s for s in answer["coverage"]["sources"] if s["source_type"] == "documents")
    assert documents["state"] == "partial"  # the capped source is not reported as complete
    assert "partial_work" in answer["limitations"]
    world.close()
