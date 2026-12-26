"""Opt-in connector watchers see only revision tokens, on budget and only while the same link is current."""

import json
from datetime import UTC, datetime, timedelta

from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.connectors import MemorySecrets
from atlas_core.contracts import validate
from atlas_core.identity import sign_request


class FakeRevisionProvider:
    def __init__(self):
        self.stamp = "fixture-v1"
        self.calls = []
        self.after_read = None

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        assert scope == "watch_revision"
        self.calls.append(scope)
        if self.after_read is not None:
            self.after_read()
        return {"revision": self.stamp} if self.stamp else {"unsupported": True}


def test_opt_in_external_watch_is_bounded_and_disconnect_invalidates_late_reply(tmp_path):
    adapter = FakeRevisionProvider()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": adapter})
    world.clock.now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    core = world.build()
    try:
        fields = {"address": "https://synthetic.invalid", "token": "test-not-a-real-token"}
        hub = core.connectors
        hub.link("home", fields)
        watchers = core.source_watch
        name = "connector_home"
        initial = watchers.listing()
        validate("WatcherList", initial, "1.1")
        assert next(row for row in initial["watchers"] if row["watcher_id"] == name)["state"] == "paused"
        core._poll_external_watchers()
        assert adapter.calls == []
        path = "/v1/watchers/settings"
        body = json.dumps({"watcher_id": name, "paused": False, "cadence_minutes": 5, "daily_budget": 4}).encode()
        owner = sign_request(world.key, "client-mac-0001", "POST", path, body, world.clock(), version="1.1")
        phone = sign_request(world.device_key, "phone-device-0001", "POST", path, body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", path, phone, body)).status == 403
        configured = core.api.handle(Request("POST", path, owner, body))
        assert configured.status == 200 and adapter.calls == []
        validate("WatcherList", json.loads(configured.body), "1.1")
        core._poll_external_watchers()
        core._poll_external_watchers()
        assert len(adapter.calls) == 1 and core.notifications.listing()["notifications"] == []
        world.clock.now += timedelta(minutes=5)
        adapter.stamp = "fixture-v2"
        core._poll_external_watchers()
        (first,) = core.notifications.listing()["notifications"]
        assert first["kind"] == "source_changed" and first["record_id"] == name
        assert "fixture-v2" not in (core.config.data_dir / "watchers.json").read_text()
        world.clock.now += timedelta(minutes=5)
        adapter.stamp = None
        core._poll_external_watchers()
        status = next(row for row in watchers.listing()["watchers"] if row["watcher_id"] == name)
        assert status["last_poll_unavailable"] and status["polls_today"] == 3
        world.clock.now += timedelta(minutes=5)
        adapter.stamp = "fixture-v3"
        adapter.after_read = lambda: hub.unlink("home")
        core._poll_external_watchers()
        assert core.notifications.listing()["notifications"] == []  # a disconnected link may not reveal even its old change notices
        adapter.after_read = None
        hub.link("home", fields)
        world.clock.now += timedelta(minutes=5)
        core._poll_external_watchers()
        assert len(adapter.calls) == 4  # replacement link has not been opted in
        assert core.notifications.listing()["notifications"] == []  # no old notification resurrects
    finally:
        world.close()


def test_slow_initial_link_cannot_restore_an_account_after_the_owner_disconnects():
    import threading

    from atlas_core.actions import ActionGateway
    from atlas_core.connectors import ConnectorHub

    entered, finish = threading.Event(), threading.Event()

    class SlowLink(FakeRevisionProvider):
        def check(self, credentials):
            entered.set()
            assert finish.wait(3)
            return "ok"

    hub = ConnectorHub(ActionGateway(), MemorySecrets(), {"home": SlowLink()})
    result = []
    worker = threading.Thread(target=lambda: result.append(hub.link("home", {"address": "https://synthetic.invalid", "token": "fixture"})))
    worker.start()
    try:
        assert entered.wait(3)
        assert hub.unlink("home")["state"] == "not_connected"
    finally:
        finish.set()
        worker.join(timeout=3)
    assert result[0]["state"] == "not_connected" and not hub.may_watch("home")


def test_slow_check_of_previous_credentials_cannot_change_replacement_authority():
    import threading

    from atlas_core.actions import ActionGateway
    from atlas_core.connectors import ConnectorHub

    entered, finish = threading.Event(), threading.Event()

    class AccountCheck(FakeRevisionProvider):
        delay = False

        def check(self, credentials):
            if credentials.get("token") == "replacement":
                return "unreachable"
            if self.delay:
                entered.set()
                assert finish.wait(3)
            return "ok"

    adapter = AccountCheck()
    hub = ConnectorHub(ActionGateway(), MemorySecrets(), {"home": adapter})
    fields = {"address": "https://synthetic.invalid", "token": "fixture"}
    assert hub.link("home", fields)["state"] == "connected"
    adapter.delay = True
    worker = threading.Thread(target=lambda: hub.check("home"))
    worker.start()
    try:
        assert entered.wait(3)
        assert hub.link("home", {**fields, "token": "replacement"})["state"] == "needs_attention"
    finally:
        finish.set()
        worker.join(timeout=3)
    assert next(row for row in hub.listing()["connectors"] if row["id"] == "home")["state"] == "needs_attention"
    assert not hub.may_watch("home")


def test_damaged_saved_external_watch_stays_paused_until_signed_owner_resumes(tmp_path):
    adapter = FakeRevisionProvider()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": adapter})
    world.clock.now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    try:
        core = world.build()
        core.connectors.link("home", {"address": "https://synthetic.invalid", "token": "test-not-a-real-token"})
        name = "connector_home"
        state = core.config.data_dir / "watchers.json"
        core.close()
        state.write_text(json.dumps({name: {"paused": False, "cadence_minutes": -10, "daily_budget": 4}}), encoding="utf-8")
        core = world.build()
        core.connectors.check("home")  # revalidate the synthetic link on restart without reading the revision
        core._poll_external_watchers()
        assert adapter.calls == []
        report = core.source_watch.listing()
        validate("WatcherList", report, "1.1")
        assert next(row for row in report["watchers"] if row["watcher_id"] == name)["state"] == "paused"
        body = json.dumps({"watcher_id": name, "paused": False, "cadence_minutes": 5, "daily_budget": 4}).encode()
        target = "/v1/watchers/settings"
        from_device = sign_request(world.device_key, "phone-device-0001", "POST", target, body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", target, from_device, body)).status == 403
        core._poll_external_watchers()
        assert adapter.calls == []
        from_owner = sign_request(world.key, "client-mac-0001", "POST", target, body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", target, from_owner, body)).status == 200
        core._poll_external_watchers()
        assert adapter.calls == ["watch_revision"]
    finally:
        world.close()


def test_owner_revocation_during_a_link_check_cannot_save_new_provider_credentials(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    adapter = FakeRevisionProvider()
    secret_store = MemorySecrets()
    world = OpsWorld(tmp_path, secrets=secret_store, connector_adapters={"home": adapter})
    try:
        core = world.build()
        own = _api(world, core)

        def revoke_during_remote_check(_credentials):
            world.clients.revoke("client-mac-0001")
            return "ok"

        monkeypatch.setattr(adapter, "check", revoke_during_remote_check)
        request = {"fields": {"address": "https://synthetic.invalid", "token": "fixture"}}
        assert own("POST", "/v1/connectors/home/connect", request, status=403)["code"] == "forbidden"
        assert not secret_store.items and core.connectors.watcher_binding("home") is None
    finally:
        world.close()
