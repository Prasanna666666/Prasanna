"""Connector results stay bound to the exact authenticated link, even while the provider is busy."""

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError


class Bridge:
    verdict = "ok"
    on_read = None

    def __init__(self):
        self.reads = []

    def check(self, credentials):
        return self.verdict

    def read(self, scope, credentials):
        self.reads.append(scope)
        if self.on_read:
            self.on_read()
        return {"fixture": "provider-result"}

    def act(self, action, payload, credentials):
        raise AssertionError("A read must not call the action endpoint")


def link(hub, token="synthetic"):
    return hub.link("home", {"address": "https://example.invalid", "token": token})


def test_connector_never_reads_when_unverified_or_revoked():
    bridge, secrets = Bridge(), MemorySecrets()
    hub = ConnectorHub(ActionGateway(), secrets, {"home": bridge})
    link(hub)
    restarted = ConnectorHub(ActionGateway(), secrets, {"home": bridge})
    with pytest.raises(CoreError, match="source_denied"):
        restarted.read("home", "device_state")
    assert not restarted.may_watch("home") and not bridge.reads
    restarted.check("home")
    assert restarted.read("home", "device_state") == {"fixture": "provider-result"}
    bridge.verdict = "unreachable"
    restarted.check("home")
    with pytest.raises(CoreError, match="source_denied"):
        restarted.read("home", "device_state")
    assert bridge.reads == ["device_state"]


@pytest.mark.parametrize("replace", [False, True])
def test_result_is_withheld_when_the_owner_unlinks_or_relinks_during_a_read(replace):
    bridge = Bridge()
    hub = ConnectorHub(ActionGateway(), MemorySecrets(), {"home": bridge})
    link(hub)

    def change():
        hub.unlink("home")
        if replace:
            link(hub, "replacement")

    bridge.on_read = change
    with pytest.raises(CoreError, match="source_denied"):
        hub.read("home", "device_state")
    assert bridge.reads == ["device_state"]
    bridge.on_read = None
    if replace:
        assert hub.read("home", "device_state") == {"fixture": "provider-result"}
    else:
        with pytest.raises(CoreError, match="source_denied"):
            hub.read("home", "device_state")
        assert bridge.reads == ["device_state"]


@pytest.mark.parametrize(
    ("connector", "action", "state", "category"),
    [
        ("home", "unlock_door", "unlocked", 4),
        ("messaging", "send_message", "sent", 1),
        ("work", "post_message", "sent", 1),
        ("cloud_storage", "upload", "uploaded", 1),
    ],
)
@pytest.mark.parametrize("reply_mode", ["matched", "bare", "wrong", "pending", "late_revocation"])
def test_signed_consequential_bridge_requires_exact_completed_effect_not_generic_success(
    tmp_path,
    connector,
    action,
    state,
    category,
    reply_mode,
):
    from test_first_use_workflow import _api
    from test_operations_api import OpsWorld

    from atlas_core.actions import binding_of

    activity = []
    name = f"{connector}.{action}"

    class EffectBridge(Bridge):
        def act(self, performed, payload, _credentials):
            assert performed == action
            activity.append(payload)
            if reply_mode == "late_revocation":
                core.connectors.unlink(connector)
            if reply_mode == "bare":
                return {"done": True}
            other = payload | {"target": "other-fixture"}
            return {
                "done": True,
                "effect_reference": "provider-fixture-001",
                "effect_binding": binding_of(name, other if reply_mode == "wrong" else payload),
                "effect_state": "pending" if reply_mode == "pending" else state,
                "vendor_private_debug": "must-not-be-published",
            }

    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={connector: EffectBridge()})
    core = world.build()
    try:
        call = _api(world, core)
        call("POST", f"/v1/connectors/{connector}/connect", {"fields": {"address": "https://example.invalid", "token": "synthetic"}})
        payload = {"target": "owner-fixture"}
        draft = {"action": name, "payload": payload, "idempotency_key": "test-effect-preview"}
        preview = call("POST", "/v1/actions", draft)
        assert preview["status"] == "needs_approval" and preview["category"] == category and activity == []
        approval = preview["approval_id"]
        assert call("POST", "/v1/actions/approve", {"approval_id": approval})["granted"]
        confirmed = draft | {"approval_id": approval, "idempotency_key": "test-effect-confirm"}
        result = call("POST", "/v1/actions", confirmed)
        assert activity == [payload] and "must-not-be-published" not in repr(result)
        if reply_mode == "matched":
            assert result["status"] == "done"
            assert result["result"]["effect_state"] == state
        else:
            assert result["status"] == "failed" and result["code"] == "outcome_unknown"
        if reply_mode == "late_revocation":
            call("POST", f"/v1/connectors/{connector}/connect", {"fields": {"address": "https://example.invalid", "token": "replacement"}})
        again = call("POST", "/v1/actions", confirmed)
        assert again["status"] == result["status"] and activity == [payload]
        receipts = call("GET", "/v1/actions/receipts")["receipts"]
        assert receipts[0]["status"] == ("done" if reply_mode == "matched" else "outcome_unknown")
        assert "owner-fixture" not in repr(receipts)
    finally:
        world.close()
