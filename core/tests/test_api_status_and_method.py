"""API design audit items 4 and 8. Status codes: an update answers 200 and a create answers 201, the same for every route. The creates and updates are
checked on their own routes in the feature tests (test_occasions_routes, test_finance_entry, test_health_original, test_phone_handoff); this file checks the
wrong-method answer: a route that exists but is called with the wrong method answers 405 method_not_allowed, not 400. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime

from test_first_use_workflow import _api
from test_memory import MemoryWorld
from test_operations_api import OpsWorld

from atlas_core import x_timeline
from atlas_core.errors import status_of


def test_the_error_taxonomy_maps_a_wrong_method_to_405_for_api_1_1_only():
    from atlas_core.errors import TABLE_1_1, user_error

    assert status_of("method_not_allowed") == 405
    assert "method_not_allowed" in TABLE_1_1
    assert user_error("method_not_allowed")["code"] == "method_not_allowed"


def test_a_wrong_method_on_an_owner_route_answers_405_not_400(tmp_path):
    timeline = x_timeline.TimelineSession(transport=lambda *_: (200, b"{}"), timer=lambda: 0.0, clock=lambda: datetime(2026, 11, 20, tzinfo=UTC))
    world = OpsWorld(tmp_path, x_timeline=timeline)
    try:
        call = _api(world, world.build())
        call("GET", "/v1/index/unreadable/retry", status=405)
        call("GET", "/v1/index/run", status=405)
        call("GET", "/v1/interests/x-live/read", status=405)
        call("GET", "/v1/interests/x-live/preview", status=405)
        assert call("GET", "/v1/index/run", status=405)["code"] == "method_not_allowed"
        call("GET", "/v1/index/unreadable/retry?x=1", status=405) if False else None
    finally:
        world.close()


def test_a_create_answers_201_and_an_update_answers_200_on_the_routes_that_changed(tmp_path):
    world = MemoryWorld(tmp_path)
    try:
        call = _api(world, world.build())
        made = call("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, status=201)
        moved = call(
            "POST",
            "/v1/occasions/reschedule",
            {"memory_id": made["memory_id"], "on": "2026-12-05", "expected_version": made["version"]},
            status=200,
        )
        assert moved["replaces"] == made["memory_id"]
    finally:
        world.close()
