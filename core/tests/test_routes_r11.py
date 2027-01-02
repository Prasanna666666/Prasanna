"""R11 owner routes (PRD-4-09, UC-015, UC-016, UC-035). Synthetic data only.

PRD-4-09: closing a one-off occasion and discarding a held occasion record erase memory, so both go through the memory.erase
approval gate: the first request is held (needs_approval) and deletes nothing; the approved retry deletes the record.
"""

from __future__ import annotations

from test_memory import MemoryWorld

from atlas_core.service import OccasionsAdapter


def _occasion_core(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    core.api._occasions = OccasionsAdapter(core.api._memory, lambda: world.clock().date())
    return world, core, _api(world, core)


def test_closing_a_one_off_occasion_is_held_for_approval_and_erases_nothing_until_approved(tmp_path):
    _world, core, call = _occasion_core(tmp_path)
    try:
        made = call("POST", "/v1/occasions/date", {"person": "Ana", "kind": "visit", "on": "2026-12-01", "yearly": False}, status=201)
        held = call("POST", "/v1/occasions/done", {"memory_id": made["memory_id"]})
        assert held["status"] == "needs_approval" and held["code"] == "category_3"
        assert held["exact_payload"] == {"memory_ids": [made["memory_id"]]}
        assert [row["memory_id"] for row in call("GET", "/v1/occasions")["commitments"]] == [made["memory_id"]]
        call("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]})
        closed = call("POST", "/v1/occasions/done", {"memory_id": made["memory_id"], "approval_id": held["approval_id"]})
        assert closed == {"memory_id": made["memory_id"], "closed": True}
        assert call("GET", "/v1/occasions")["commitments"] == []
    finally:
        core.close()


def test_a_yearly_occasion_is_kept_without_any_approval(tmp_path):
    _world, core, call = _occasion_core(tmp_path)
    try:
        made = call("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, status=201)
        assert call("POST", "/v1/occasions/done", {"memory_id": made["memory_id"]}) == {"memory_id": made["memory_id"], "closed": False, "reason": "yearly"}
        assert [row["memory_id"] for row in call("GET", "/v1/occasions")["commitments"]] == [made["memory_id"]]
    finally:
        core.close()


def test_discarding_a_held_occasion_is_held_for_approval_and_erases_nothing_until_approved(tmp_path):
    _world, core, call = _occasion_core(tmp_path)
    try:
        made = call("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, status=201)
        core.api._memory.correct(made["memory_id"], made["version"], "Sam's birthday moved to 2 Dec")
        held = call("POST", "/v1/occasions/held/discard", {"memory_id": made["memory_id"]})
        assert held["status"] == "needs_approval" and held["code"] == "category_3"
        assert [row["memory_id"] for row in call("GET", "/v1/occasions")["held"]] == [made["memory_id"]]
        call("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]})
        gone = call("POST", "/v1/occasions/held/discard", {"memory_id": made["memory_id"], "approval_id": held["approval_id"]})
        assert gone == {"memory_id": made["memory_id"], "discarded": True}
        assert call("GET", "/v1/occasions")["held"] == []
    finally:
        core.close()
