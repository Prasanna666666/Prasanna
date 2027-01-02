"""Connectors: one catalogue, one adapter interface, the same approval rules for every integration, credentials only in the secret store, and a service that does not answer is never called connected.

A synthetic service implements the Atlas connector profile on 127.0.0.1 (so no real vendor, account or device is involved) and a vendor adapter is plugged in under the same id.
"""

from __future__ import annotations

import http.server
import json
import threading

import pytest
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.actions import binding_of
from atlas_core.connectors import MemorySecrets, RestProfileAdapter, catalogue

pytestmark = pytest.mark.criterion(15)
TOKEN = "synthetic-token-value-1"


def _optional_read(path):
    if path == "/atlas/v1/read/energy":
        return 200, {
            "starts_at": "2026-10-25T00:00:00+02:00", "ends_at": "2026-10-26T00:00:00+01:00", "intervals": [
                {"starts_at": "2026-10-25T00:00:00+02:00", "ends_at": "2026-10-25T02:00:00+01:00", "energy_wh": 605, "quality": "measured"},
            ],
        }  # fmt: skip
    return 404, {}


class Service:
    """The profile: `/atlas/v1/ping`, `/atlas/v1/read/{scope}`, `/atlas/v1/act/{action}`, bearer token. A light that is on or off; `fail` makes every act fail."""

    def __init__(self):
        self.light, self.calls, self.fail, self.sent, self.accept, self.undo_mode = "off", [], False, [], True, None
        self.account = None  # the provider account the ping names (UC-043); None: the ping names none
        service = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _reply(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorised(self):
                return service.accept and self.headers.get("Authorization") == f"Bearer {TOKEN}"

            def do_GET(self):
                service.calls.append(self.path)
                if not self._authorised():
                    return self._reply(401, {})
                if self.path == "/atlas/v1/ping":
                    return self._reply(200, {"ok": True} | ({"account": service.account} if service.account else {}))
                if self.path == "/atlas/v1/read/device_state":
                    return self._reply(200, {"light": service.light})
                return self._reply(*_optional_read(self.path))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                service.calls.append(self.path)
                if not self._authorised():
                    return self._reply(401, {})
                if service.fail:
                    return self._reply(500, {})
                if self.path == "/atlas/v1/act/control_device":
                    previous = {"light": service.light}
                    service.light = body["light"]
                    if service.undo_mode == "missing":
                        return self._reply(200, {"done": True})
                    if service.undo_mode == "malformed":
                        return self._reply(200, {"done": True, "previous": ["not", "an", "object"]})
                    return self._reply(200, {"done": True, "previous": previous})
                if self.path == "/atlas/v1/act/unlock_door":
                    service.sent.append(body)
                    return self._reply(
                        200,
                        {
                            "done": True,
                            "effect_state": "unlocked",
                            "effect_binding": binding_of("home.unlock_door", body),
                            "effect_reference": "synthetic-lock-receipt",
                        },
                    )
                return self._reply(404, {})

            def log_message(self, *args):
                return None

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def rig(tmp_path):
    service, secrets = Service(), MemorySecrets()
    (tmp_path / "a").mkdir()
    world = OpsWorld(tmp_path / "a", secrets=secrets)
    world.build().start()
    yield world, service, secrets
    world.close()
    service.close()


def test_the_catalogue_is_data_and_every_integration_states_its_scopes_offline_retention_and_failure_behaviour():
    entries = catalogue()
    assert {"home", "travel", "work", "shopping", "messaging", "cloud_storage"} <= set(entries)
    for entry in entries.values():
        assert entry.read_scopes and entry.offline and entry.retention and entry.failure
        assert entry.writes or entry.id in {"weather", "brokerage", "sports_feed", "github_work", "local_files", "desktop", "apple_mail"}
        assert all(w["effect"] in ("reversible", "send", "spend", "unlock") for w in entry.writes)


def test_the_owner_connects_checks_and_disconnects_and_the_token_is_stored_once_and_never_returned(rig):
    world, service, secrets = rig
    owner = world.client()
    home = next(c for c in owner.connectors() if c["id"] == "home")
    assert home["state"] == "not_connected" and [f["name"] for f in home["fields"]] == ["address", "token"]
    assert {w["name"]: w["approval"] for w in home["writes"]} == {
        "control_device": "never",
        "set_heating_target": "never",
        "unlock_door": "always",
    }  # the closed approval list, shown in advance
    wrong = owner.connect_connector("home", service.address, "not-the-token")
    assert wrong["state"] == "not_connected" and wrong["problem"] == "unauthorised" and secrets.items == {}  # nothing stored for refused credentials
    ok = owner.connect_connector("home", service.address, TOKEN)
    assert ok["state"] == "connected" and TOKEN not in json.dumps(ok) and TOKEN not in json.dumps(owner.connectors())
    assert TOKEN in secrets.items["connector-home"]  # only in the secret store
    assert owner.check_connector("home")["state"] == "connected"
    service.close()
    assert owner.check_connector("home")["state"] == "needs_attention"  # a service that does not answer is never called connected
    gone = owner.disconnect_connector("home")
    assert gone["state"] == "not_connected" and "connector-home" not in secrets.items
    with pytest.raises(atlas_client.ClientError) as e:
        world.device().connectors()
    assert e.value.code == "forbidden"


def test_a_reversible_change_is_prompt_free_and_undoable_while_unlocking_a_door_needs_the_owners_approval(rig):
    world, service, _ = rig
    owner = world.client()
    owner.connect_connector("home", service.address, TOKEN)
    done = owner.act("home.control_device", {"light": "on"})
    assert done["status"] == "done" and service.light == "on" and done["category"] is None
    owner.undo(done["action_id"])
    assert service.light == "off"  # put back what it replaced
    asked = owner.act("home.unlock_door", {"door": "front"})
    assert asked["status"] == "needs_approval" and asked["category"] == 4 and service.sent == []  # nothing happened yet
    owner.approve(asked["approval_id"])
    after = owner.act("home.unlock_door", {"door": "front"}, approval_id=asked["approval_id"])
    assert after["status"] == "done" and service.sent == [{"door": "front"}]


def test_connector_undo_fails_closed_when_previous_state_or_credentials_are_unavailable(rig):
    world, service, _ = rig
    owner = world.client()
    owner.connect_connector("home", service.address, TOKEN)

    service.undo_mode = "missing"
    missing = owner.act("home.control_device", {"light": "on"})
    assert missing["status"] == "failed" and missing["code"] == "outcome_unknown"

    service.undo_mode = "malformed"
    malformed = owner.act("home.control_device", {"light": "off"})
    assert malformed["status"] == "failed" and malformed["code"] == "outcome_unknown"

    service.undo_mode = None
    disconnected = owner.act("home.control_device", {"light": "on"})
    assert disconnected["status"] == "done"
    owner.disconnect_connector("home")
    assert owner.undo(disconnected["action_id"])["code"] == "undo_conflict"


def test_disconnecting_refuses_every_action_and_a_command_the_service_did_not_confirm_is_not_reported_done(rig):
    world, service, _ = rig
    owner = world.client()
    assert owner.act("home.control_device", {"light": "on"})["status"] == "refused"  # never connected: refused, not attempted
    owner.connect_connector("home", service.address, TOKEN)
    service.fail = True
    assert owner.act("home.control_device", {"light": "on"})["status"] == "failed" and service.light == "off"
    service.fail = False
    owner.disconnect_connector("home")
    assert owner.act("home.control_device", {"light": "on"})["status"] == "refused"
    owner.connect_connector("home", service.address, TOKEN)
    assert owner.act("home.control_device", {"light": "on"})["status"] == "done"  # connecting again works


def test_a_vendors_own_adapter_replaces_the_bundled_one_without_changing_anything_else(tmp_path):
    class VendorAdapter:
        def __init__(self):
            self.acted = []

        def check(self, credentials):
            return "ok"

        def read(self, scope, credentials):
            return {"scope": scope}

        def act(self, action, payload, credentials):
            self.acted.append((action, payload))
            return {"done": True, "previous": {"light": "off"}}

    vendor, secrets = VendorAdapter(), MemorySecrets()
    (tmp_path / "a").mkdir()
    world = OpsWorld(tmp_path / "a", secrets=secrets, connector_adapters={"home": vendor})
    world.build().start()
    try:
        owner = world.client()
        assert owner.connect_connector("home", "http://127.0.0.1:1", "any-token")["state"] == "connected"  # the vendor's check decides, not the profile
        assert owner.act("home.control_device", {"light": "on"})["status"] == "done" and vendor.acted == [("control_device", {"light": "on"})]
        assert isinstance(RestProfileAdapter(), RestProfileAdapter)
    finally:
        world.close()


def test_connector_traffic_only_goes_where_the_owner_pointed_it_and_never_plain_http_to_the_public_internet():
    from atlas_core.connector_transport import permitted

    assert (
        permitted("https://api.example.com/x")
        and permitted("http://127.0.0.1:8080/x")
        and permitted("http://192.168.1.20/x")
        and permitted("http://hub.local/x")
        and permitted("http://100.64.0.7/x")
        and permitted("http://mac.tail1234.ts.net/x")
    )
    assert (
        not permitted("http://api.example.com/x") and not permitted("ftp://127.0.0.1/x") and not permitted("file:///etc/passwd") and not permitted("http:///x")
    )


def _acts(service):
    return [c for c in service.calls if "/act/" in c]


def test_only_a_positively_authenticated_check_lets_a_connector_act_and_any_later_failure_takes_that_authority_away(rig):
    world, service, _ = rig
    owner = world.client()
    owner.connect_connector("home", service.address, TOKEN)
    assert owner.act("home.control_device", {"light": "on"})["status"] == "done"
    service.accept = False  # the service revokes the token on its side
    assert owner.check_connector("home")["state"] == "needs_attention"
    before = len(service.calls)
    refused = owner.act("home.control_device", {"light": "off"})
    assert refused["status"] == "refused" and len(service.calls) == before  # refused without a single network call to the service
    assert owner.act("home.unlock_door", {"door": "front"})["status"] == "refused" and _acts(service) == ["/atlas/v1/act/control_device"]
    service.accept = True  # a later successful check is the explicit re-enable
    assert owner.check_connector("home")["state"] == "connected"
    assert owner.act("home.control_device", {"light": "off"})["status"] == "done"


def test_a_service_that_was_not_reachable_when_connected_is_kept_but_cannot_act_until_a_check_succeeds(rig):
    world, service, secrets = rig
    owner = world.client()
    service.accept = False
    shown = owner.connect_connector("home", service.address, TOKEN)
    assert shown["state"] == "not_connected" and shown["problem"] == "unauthorised"  # refused credentials are not stored
    service.close()
    unreachable = owner.connect_connector("home", service.address, TOKEN)
    assert (
        unreachable["state"] == "needs_attention" and unreachable["problem"] == "unreachable" and "connector-home" in secrets.items
    )  # kept, so it can be checked later
    assert owner.act("home.control_device", {"light": "on"})["status"] == "refused"  # but it may not act


def test_after_a_restart_no_connector_acts_until_it_has_been_checked_in_this_run(tmp_path):
    from atlas_core.actions import ActionGateway
    from atlas_core.connectors import ConnectorHub

    service, secrets = Service(), MemorySecrets()
    try:
        secrets.items["connector-home"] = json.dumps({"address": service.address, "token": TOKEN})
        gateway = ActionGateway(
            lambda: __import__("datetime").datetime.now(__import__("datetime").UTC),
            __import__("atlas_core.actions", fromlist=["AuditFile"]).AuditFile(tmp_path / "audit.jsonl"),
            [],
        )
        hub = ConnectorHub(gateway, secrets)
        assert gateway.propose("home.control_device", {"light": "on"}, origin="owner_request", idempotency_key="k0000001").status == "refused"
        assert next(c for c in hub.listing()["connectors"] if c["id"] == "home")["problem"] == "unverified"
        assert "_link" not in json.loads(secrets.items["connector-home"])
        hub.verify_all()
        saved = json.loads(secrets.items["connector-home"])
        assert saved["_link"] and saved["address"] == service.address and saved["token"] == TOKEN
        completed = gateway.propose("home.control_device", {"light": "on"}, origin="owner_request", idempotency_key="k0000002")
        assert completed.status == "done" and service.light == "on"
        hub.verify_all()
        assert json.loads(secrets.items["connector-home"]) == saved
        assert gateway.undo(completed.action_id).status == "done" and service.light == "off"
    finally:
        service.close()


def test_verified_legacy_connection_stays_blocked_if_undo_binding_cannot_be_saved(tmp_path):
    from datetime import UTC, datetime

    from atlas_core.actions import ActionGateway, AuditFile
    from atlas_core.connectors import ConnectorHub
    from atlas_core.macos import KeychainError

    class LockedSecrets(MemorySecrets):
        def set(self, _name, _value):
            raise KeychainError()

    class Verified:
        def check(self, _credentials):
            return "ok"

        def act(self, *_):
            pytest.fail("No action may reach the connector without a persisted binding")

    secrets = LockedSecrets()
    secrets.items["connector-home"] = json.dumps({"address": "https://fixture.invalid", "token": TOKEN})
    gateway = ActionGateway(lambda: datetime.now(UTC), AuditFile(tmp_path / "audit.jsonl"), [])
    hub = ConnectorHub(gateway, secrets, {"home": Verified()})
    status = hub.check("home")
    assert (status["state"], status["problem"]) == ("needs_attention", "unverified")
    assert gateway.propose("home.control_device", {"light": "on"}, origin="owner_request", idempotency_key="k0000001").status == "refused"


def test_a_check_that_raises_takes_the_connectors_authority_away_instead_of_leaving_it(rig):
    """ATLAS-CONN-103: an unexpected exception during a re-check is 'did not answer', exactly like verify_all treats it."""
    world, service, _ = rig
    owner = world.client()
    owner.connect_connector("home", service.address, TOKEN)
    assert owner.act("home.control_device", {"light": "on"})["status"] == "done"
    hub = world.cores[-1].connectors
    adapter = hub._adapters["home"]
    original = adapter.check
    adapter.check = lambda credentials: (_ for _ in ()).throw(RuntimeError("adapter bug"))
    try:
        assert owner.check_connector("home")["state"] != "connected"
        before = len(service.calls)
        assert owner.act("home.control_device", {"light": "off"})["status"] == "refused" and len(service.calls) == before
    finally:
        adapter.check = original
    assert owner.check_connector("home")["state"] == "connected"


def test_uc_l12_a_connector_payload_changed_after_the_owner_approved_it_is_refused_over_the_signed_api(rig):
    """UC-L12 end to end over the signed API 1.1, as the app's Connections screen drives it: the owner proposes a connector action that needs approval, sees
    the exact payload, approves it; a request that then carries a different payload with that approval is not run (it asks again, for the new payload), and
    only the exact payload that was previewed runs, once."""
    from atlas_core import contracts

    world, service, _ = rig
    owner = world.client()
    owner.connect_connector("home", service.address, TOKEN)
    previewed = {"door": "front"}
    asked = owner.act("home.unlock_door", previewed)
    contracts.validate("ActionOutcome", asked, "1.1")
    assert asked["status"] == "needs_approval" and asked["exact_payload"] == previewed and service.sent == []
    changed_before = owner.act("home.unlock_door", {"door": "back"}, approval_id=asked["approval_id"])
    assert changed_before["status"] == "needs_approval" and changed_before["approval_id"] != asked["approval_id"] and service.sent == []
    assert owner.approve(asked["approval_id"]) is True
    changed_after = owner.act("home.unlock_door", {"door": "back"}, approval_id=asked["approval_id"])
    contracts.validate("ActionOutcome", changed_after, "1.1")
    assert changed_after["status"] == "needs_approval" and changed_after["exact_payload"] == {"door": "back"} and service.sent == []  # refused: never run
    added = owner.act("home.unlock_door", {"door": "front", "also": "garage"}, approval_id=asked["approval_id"])
    assert added["status"] == "needs_approval" and service.sent == []  # an added field is a material change too
    exact = owner.act("home.unlock_door", previewed, approval_id=asked["approval_id"])
    contracts.validate("ActionOutcome", exact, "1.1")
    assert exact["status"] == "done" and service.sent == [previewed]
    again = owner.act("home.unlock_door", previewed, approval_id=asked["approval_id"])
    assert again["status"] == "refused" and service.sent == [previewed]  # consumed exact approval cannot replay


def test_energy_report_requires_the_owner_and_an_explicit_connected_read(rig):
    world, bridge, _ = rig
    owner, phone = world.client(), world.device()
    path = "/v1/home/energy"
    assert owner._json("GET", path) == {"status": "not_connected", "summary": None}
    assert bridge.calls == []
    with pytest.raises(atlas_client.ClientError) as error:
        phone._json("GET", path)
    assert error.value.code == "forbidden"
    assert bridge.calls == []
    owner.connect_connector("home", bridge.address, TOKEN)
    energy = owner._json("GET", path)
    assert energy["status"] == "available"
    assert energy["summary"]["measured_wh"] == 605
    assert energy["summary"]["estimated_seconds"] == 0
    assert energy["summary"]["missing_seconds"] == 79_200
    assert bridge.calls.count("/atlas/v1/read/energy") == 1
    owner.disconnect_connector("home")
    assert owner._json("GET", path) == {"status": "not_connected", "summary": None}
    assert bridge.calls.count("/atlas/v1/read/energy") == 1


def test_a_failed_relink_revokes_an_already_enabled_connector_at_once(rig):
    """ATLAS-CONN-085: a re-link the service now refuses must not leave the earlier authority in force."""
    world, service, _ = rig
    owner = world.client()
    assert owner.connect_connector("home", service.address, TOKEN)["state"] == "connected"
    assert owner.act("home.control_device", {"light": "on"})["status"] == "done"
    service.accept = False  # the service now refuses the token
    refused = owner.connect_connector("home", service.address, TOKEN)
    assert refused["state"] == "not_connected" and refused["problem"] == "unauthorised"
    assert owner.act("home.control_device", {"light": "off"})["status"] == "refused"


def test_a_relink_to_a_different_provider_account_is_refused_and_the_old_link_is_revoked(rig):
    """UC-043: the same connector never silently binds a different account. The refused link leaves the old account's authority revoked; the same account can link again."""
    world, service, _ = rig
    owner = world.client()
    service.account = "acct-alice"
    assert owner.connect_connector("home", service.address, TOKEN)["state"] == "connected"
    assert owner.act("home.control_device", {"light": "on"})["status"] == "done"
    service.account = "acct-bob"
    refused = owner.connect_connector("home", service.address, TOKEN)
    assert refused["state"] == "not_connected" and refused["problem"] == "identity_changed"
    assert owner.act("home.control_device", {"light": "off"})["status"] == "refused"
    service.account = "acct-alice"
    assert owner.connect_connector("home", service.address, TOKEN)["state"] == "connected"
