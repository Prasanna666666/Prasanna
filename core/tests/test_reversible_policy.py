"""The owner can stop new reversible writes without hiding prior receipts or blocking undo."""

import json

from test_first_use_workflow import _api
from test_operations_api import NOTE, OpsWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request

PATH = "/v1/actions/policy"


def test_read_only_choice_survives_restart_and_does_not_erase_receipts(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        owner = _api(world, core)
        assert owner("GET", PATH) == {"allow_reversible_writes": True}
        made = owner("POST", "/v1/actions", {"action": "notes.create", "idempotency_key": "create-before-pausing", "payload": NOTE})
        assert made["status"] == "done"
        assert owner("POST", PATH, {"allow_reversible_writes": False}) == {"allow_reversible_writes": False}

        data = json.dumps({"allow_reversible_writes": True}).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", PATH, data, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", PATH, headers, data)).status == 403

        core.close()
        world.cores.clear()
        restarted = world.build()
        owner = _api(world, restarted)
        assert owner("GET", PATH) == {"allow_reversible_writes": False}
        new = {"action": "notes.create", "idempotency_key": "attempt-during-pause", "payload": {**NOTE, "id": "n2"}}
        blocked = owner("POST", "/v1/actions", new)
        assert blocked["status"] == "refused" and blocked["code"] == "reversible_changes_off"
        assert restarted.edits is not None and len(restarted.edits.in_domain("notes")) == 1
        assert owner("POST", "/v1/actions/undo", {"action_id": made["action_id"]})["code"] == "undone"
        assert restarted.edits.in_domain("notes") == []
        owner("POST", PATH, {"allow_reversible_writes": True})
        assert owner("POST", "/v1/actions", new)["status"] == "done"
    finally:
        world.close()
