"""API design audit items 4 and 8. Status codes: an update answers 200 and a create answers 201, the same for every route. The creates and updates are
checked on their own routes in the feature tests (test_occasions_routes, test_finance_entry, test_health_original, test_phone_handoff); this file checks the
wrong-method answer: a route that exists but is called with the wrong method answers 405 method_not_allowed, not 400. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import yaml
from conftest import World, grant
from test_api import Harness
from test_first_use_workflow import _api
from test_memory import MemoryWorld
from test_operations_api import OpsWorld

from atlas_core import contracts, x_timeline
from atlas_core.errors import status_of

H = "x-atlas-api-version"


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


def test_a_wrong_method_is_405_on_api_1_1_and_keeps_400_on_1_0(tmp_path):
    h = Harness(World(tmp_path, [grant("documents")]))
    for method in ("GET", "DELETE"):  # /v1/tasks is served under both versions: 1.0 keeps invalid_request
        status, body = h.json(method, "/v1/tasks", version="1.0")
        assert (status, body["code"]) == (400, "invalid_request")
        status, body = h.json(method, "/v1/tasks", version="1.1", headers={H: "1.1"})
        assert (status, body["code"]) == (405, "method_not_allowed")
    # /v1/compute and the bank statement import are API 1.1 routes: a wrong method is 405 there
    status, body = h.json("GET", "/v1/compute", version="1.1", headers={H: "1.1"})
    assert (status, body["code"]) == (405, "method_not_allowed")
    assert h.json("GET", "/v1/compute", version="1.0")[0] == 404
    status, body = h.json("GET", "/v1/finance/bank-statement", version="1.1", headers={H: "1.1"})
    assert (status, body["code"]) == (405, "method_not_allowed")


def test_every_1_1_operation_declares_the_405_wrong_method_answer():
    spec = yaml.safe_load((Path(contracts.contracts_dir()) / "openapi-1.1.yaml").read_text(encoding="utf-8"))
    missing = sorted(
        f"{method.upper()} {path}"
        for path, item in spec["paths"].items()
        for method, op in item.items()
        if method in ("get", "post", "put", "delete", "patch") and "405" not in op["responses"] and path != "/v1/version"  # discovery takes any method
    )
    assert not missing, missing[:10]
