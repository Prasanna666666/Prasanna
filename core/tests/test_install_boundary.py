"""A normal Atlas task cannot widen its action authority into app installation."""

import json

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.actions import ActionGateway, ActionSpec
from atlas_core.api import Request
from atlas_core.identity import sign_request


class UpdateFixture:
    data_schemas = None
    backup = None

    def __init__(self):
        self.attempts = []

    def install_from(self, folder, *, owner_active):
        assert owner_active()
        self.attempts.append(folder)
        return {"installed": "1.2.3", "restart_needed": True}


def test_only_the_separate_owner_route_can_reach_the_configured_updater(tmp_path):
    updates = UpdateFixture()
    world = OpsWorld(tmp_path, updates=updates)
    core = world.build()
    try:
        signed = _api(world, core)
        updater = "/v1/app/updates/install"
        payload = {"folder": str(tmp_path / "unused-release")}
        for name in ("app.install", "app.update", "deployment.publish"):
            result = signed("POST", "/v1/actions", {"action": name, "payload": payload, "idempotency_key": "test-" + name.replace(".", "-")})
            assert result["status"] == "refused" and result["code"] == "unknown_action"
        assert updates.attempts == []
        update = ActionSpec("deployment.publish", frozenset({"read"}), lambda _: {})
        with pytest.raises(ValueError, match="registry is sealed"):
            core.action_gateway.register(update)
        with pytest.raises(ValueError, match="reserved"):
            ActionGateway().register(ActionSpec("app.update", frozenset({"read"}), lambda _: {}))
        data = json.dumps(payload).encode()
        mobile = sign_request(world.device_key, "phone-device-0001", "POST", updater, data, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", updater, mobile, data)).status == 403
        assert updates.attempts == []
        assert signed("POST", updater, payload)["restart_needed"] is True
        assert updates.attempts == [tmp_path / "unused-release"]  # fixture only; no archive exists
    finally:
        world.close()
