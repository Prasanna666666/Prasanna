"""R8-P1-4 (PRD-4-09, PRD 4.4 category 3): irreversible owner memory deletion needs an approval.

Synthetic data only. Memory deletion removes the memory and its version history for good (no undo), so PRD 4.4 category 3 applies:
the route must hold a delete that carries no approval_id (needs_approval) and delete nothing until the owner approves it.
"""

from __future__ import annotations

from test_memory import MemoryWorld

MARKER = "SYNTHETIC_APPROVAL_MARKER fact about a garden shed"


def test_memory_delete_without_approval_id_needs_approval_and_deletes_nothing(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        call = _api(world, core)
        made = call("POST", "/v1/memory/remember", {"text": MARKER}, status=201)
        held = call("POST", "/v1/memory/delete", {"memory_ids": [made["memory_id"]]})
        assert held["status"] == "needs_approval"
        assert held["code"] == "category_3"
        assert held["approval_id"] and held["exact_payload"] == {"memory_ids": [made["memory_id"]]}
        assert call("POST", "/v1/memory/search", {"query": ""})["items"][0]["memory_id"] == made["memory_id"]
    finally:
        core.close()


def test_an_approval_does_not_erase_a_fact_corrected_after_it_was_held(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        call = _api(world, core)
        made = call("POST", "/v1/memory/remember", {"text": MARKER}, status=201)
        body = {"memory_ids": [made["memory_id"]]}
        held = call("POST", "/v1/memory/delete", body)
        call("POST", "/v1/memory/correct", {"memory_id": made["memory_id"], "expected_version": made["version"], "text": MARKER + " corrected"})
        refused = call("POST", "/v1/memory/delete", {**body, "approval_id": held["approval_id"]}, status=409)
        assert refused["code"] == "conflict"
        assert call("POST", "/v1/memory/search", {"query": ""})["items"][0]["memory_id"] == made["memory_id"]
        again = call("POST", "/v1/memory/delete", body)
        call("POST", "/v1/actions/approve", {"approval_id": again["approval_id"]})
        call("POST", "/v1/memory/delete", {**body, "approval_id": again["approval_id"]})
        assert call("POST", "/v1/memory/search", {"query": ""})["items"] == []
    finally:
        core.close()
