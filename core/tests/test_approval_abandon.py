"""A client can revoke a recorded but unused approval, before or after a restart."""

from test_first_use_workflow import _api
from test_operations_api import OpsWorld


def test_signed_decline_invalidates_an_unused_grant_across_restart(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        approval = "/v1/actions/approve"
        route = "/v1/actions"
        request = {
            "action": "calendar.send_invitation",
            "payload": {"to": "fixture@example.invalid", "title": "Private synthetic test"},
            "idempotency_key": "atlas-test-approval-proposal",
        }
        preview = call("POST", route, request)
        assert preview["status"] == "needs_approval" and preview["exact_payload"] == request["payload"]
        approval_id = preview["approval_id"]
        assert call("POST", approval, {"approval_id": approval_id})["granted"]
        assert call("POST", approval, {"approval_id": approval_id, "decision": "decline"})["declined"]
        assert world.sent == []
        core.close()
        core = world.build()
        call = _api(world, core)
        assert not call("POST", approval, {"approval_id": approval_id})["granted"]
        retry = call("POST", route, request | {"approval_id": approval_id, "idempotency_key": "atlas-test-stale-approval"})
        assert retry["status"] == "needs_approval" and retry["approval_id"] != approval_id
        assert world.sent == []
    finally:
        world.close()
