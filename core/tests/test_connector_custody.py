from __future__ import annotations

import pytest

from atlas_core.connector_custody import ArchivedConnection, inspect, reveal, save
from atlas_core.errors import CoreError

PHRASE = "synthetic offline transfer phrase"
TOKEN = "fixture credential never in preview or receipt"
LINK = ArchivedConnection("travel", "https://bridge.example.invalid/private/connector", TOKEN)
ALLOWED = frozenset({"travel", "home"})


def test_one_encrypted_link_is_not_a_restored_permission_and_requires_exact_review(tmp_path):
    destination = tmp_path / "synthetic.atlasconnection"
    receipt = save(destination, PHRASE, LINK, allowed=ALLOWED, current=lambda: True)
    assert receipt["connector"] == "travel" and receipt["connected"] is False
    assert destination.stat().st_mode & 0o077 == 0
    before = destination.read_bytes()
    assert TOKEN.encode() not in before and LINK.address.encode() not in before
    preview = inspect(destination, PHRASE, allowed=ALLOWED)
    assert preview == {"connector": "travel", "host": "bridge.example.invalid", "review_sha256": receipt["review_sha256"], "connected": False}
    assert TOKEN not in repr(receipt) and TOKEN not in repr(LINK) and "/private/" not in repr(preview)
    assert reveal(destination, PHRASE, preview["review_sha256"], allowed=ALLOWED) == LINK
    for reviewed in ("a" * 64, "invalid"):
        with pytest.raises(CoreError):
            reveal(destination, PHRASE, reviewed, allowed=ALLOWED)
    with pytest.raises(CoreError):
        save(destination, PHRASE, LINK, allowed=ALLOWED, current=lambda: True)
    assert destination.read_bytes() == before


def test_withdrawn_connector_refuses_publication_even_after_the_encrypted_file_was_checked(tmp_path):
    authorized = iter((True, False))
    destination = tmp_path / "revoked.atlasconnection"
    with pytest.raises(CoreError, match="forbidden"):
        save(destination, PHRASE, LINK, allowed=ALLOWED, current=lambda: next(authorized))
    assert not destination.exists() and not list(tmp_path.iterdir())


@pytest.mark.parametrize("reason", ["wrong_phrase", "wrong_catalogue", "tampered", "link", "too_large"])
def test_inspection_is_content_free_on_wrong_or_untrusted_archive(tmp_path, reason):
    destination = tmp_path / "fixture.atlasconnection"
    save(destination, PHRASE, LINK, allowed=ALLOWED, current=lambda: True)
    phrase, allowed, selected = PHRASE, ALLOWED, destination
    if reason == "wrong_phrase":
        phrase += " different"
    elif reason == "wrong_catalogue":
        allowed = frozenset({"home"})
    elif reason == "tampered":
        data = destination.read_bytes()
        destination.write_bytes(data[:-1] + bytes((data[-1] ^ 1,)))
    elif reason == "link":
        selected = tmp_path / "link.atlasconnection"
        selected.symlink_to(destination)
    else:
        destination.write_bytes(b"X" * 9000)
    with pytest.raises(CoreError) as caught:
        inspect(selected, phrase, allowed=allowed)
    assert caught.value.code == "invalid_request" and TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    "address",
    [
        "http://example.invalid/",
        "https://login:password@example.invalid/",
        "https://example.invalid/?access=secret",
        "https://example.invalid/#token",
        "https://example.invalid:99999/",
        "https://example.invalid/unsafe path",
    ],
)
def test_export_requires_a_credential_free_https_address_and_never_uses_it(tmp_path, address):
    with pytest.raises(CoreError, match="invalid_request"):
        save(tmp_path / "invalid.atlasconnection", PHRASE, ArchivedConnection("travel", address, TOKEN), allowed=ALLOWED, current=lambda: True)
    assert not list(tmp_path.iterdir())


def _hub(tmp_path, name, adapter):
    from datetime import UTC, datetime

    from atlas_core.actions import ActionGateway, AuditFile
    from atlas_core.connectors import ConnectorHub, MemorySecrets

    store = MemorySecrets()
    gateway = ActionGateway(lambda: datetime.now(UTC), AuditFile(tmp_path / f"{name}-audit.jsonl"), [])
    return ConnectorHub(gateway, store, {"travel": adapter}), store


class _SyntheticEndpoint:
    def __init__(self) -> None:
        self.result = "ok"
        self.checks = []
        self.after_check = lambda: None

    def check(self, credentials):
        self.checks.append(credentials["address"])
        assert credentials["token"] == TOKEN
        self.after_check()
        return self.result

    def act(self, *_):
        pytest.fail("A connection transfer must not execute any provider action")

    def read(self, *_):
        pytest.fail("A connection transfer must not retrieve private records")


def test_protected_reconnect_requires_a_distinct_fresh_verified_link_and_exact_typed_origin(tmp_path):
    previous_service = _SyntheticEndpoint()
    previous, old_store = _hub(tmp_path, "previous", previous_service)
    assert previous.link("travel", {"address": LINK.address, "token": TOKEN})["state"] == "connected"
    last_link = previous.watcher_binding("travel")
    current = lambda: True  # noqa: E731 - test supplies a stable enrolled local owner
    file = tmp_path / "owner-selected.atlasconnection"
    receipt = previous.protect_connection("travel", file, PHRASE, owner_active=current)
    assert previous_service.checks == [LINK.address] and TOKEN in old_store.items["connector-travel"]
    new_service = _SyntheticEndpoint()
    restored, fresh = _hub(tmp_path, "new", new_service)
    assert restored.preview_protected_connection(file, PHRASE, owner_active=current)["connected"] is False
    assert fresh.items == {} and new_service.checks == []
    with pytest.raises(CoreError, match="conflict"):
        restored.reconnect_protected_connection(file, PHRASE, receipt["review_sha256"], LINK.address + "/different", owner_active=current)
    assert new_service.checks == []
    new_service.result = "unreachable"
    refused = restored.reconnect_protected_connection(file, PHRASE, receipt["review_sha256"], LINK.address, owner_active=current)
    assert refused["state"] == "not_connected" and fresh.items == {}
    new_service.result = "ok"
    connected = restored.reconnect_protected_connection(file, PHRASE, receipt["review_sha256"], LINK.address, owner_active=current)
    assert connected["state"] == "connected" and TOKEN not in repr(connected)
    assert restored.watcher_binding("travel") not in (None, last_link)
    with pytest.raises(CoreError, match="conflict"):
        restored.reconnect_protected_connection(file, PHRASE, receipt["review_sha256"], LINK.address, owner_active=current)
    assert new_service.checks == [LINK.address, LINK.address]


def test_protected_reconnect_never_stores_credentials_if_owner_revokes_during_the_only_ping(tmp_path):
    endpoint = _SyntheticEndpoint()
    hub, store = _hub(tmp_path, "fresh", endpoint)
    file = tmp_path / "owner-selected.atlasconnection"
    receipt = save(file, PHRASE, LINK, allowed=ALLOWED, current=lambda: True)
    active = True

    def end():
        nonlocal active
        active = False

    endpoint.after_check = end
    with pytest.raises(CoreError, match="forbidden"):
        hub.reconnect_protected_connection(file, PHRASE, receipt["review_sha256"], LINK.address, owner_active=lambda: active)
    assert endpoint.checks == [LINK.address] and not store.items


def test_signed_connector_recovery_never_exports_a_wire_token_or_allows_a_paired_device(tmp_path):
    import json

    from test_first_use_workflow import CLIENT, _api
    from test_operations_api import OpsWorld

    from atlas_core.api import Request
    from atlas_core.connectors import MemorySecrets
    from atlas_core.identity import sign_request

    store = MemorySecrets()
    endpoint = _SyntheticEndpoint()
    world = OpsWorld(tmp_path, secrets=store, connector_adapters={"travel": endpoint})
    core = world.build()
    try:
        call = _api(world, core)
        call("POST", "/v1/connectors/travel/connect", {"fields": {"address": LINK.address, "token": TOKEN}})
        dest = tmp_path / "chosen.atlasconnection"
        protected = {"connector": "travel", "path": str(dest), "passphrase": PHRASE}
        raw = json.dumps(protected).encode()
        operation = "/v1/connectors/protect"
        device = sign_request(world.device_key, "phone-device-0001", "POST", operation, raw, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", operation, device, raw)).status == 403
        assert not dest.exists()
        assert call("POST", operation, protected)["connected"] is False
        call("POST", "/v1/connectors/travel/disconnect", {})
        endpoint.checks.clear()
        preview = call("POST", "/v1/connectors/inspect-protected", {"path": str(dest), "passphrase": PHRASE})
        assert endpoint.checks == [] and preview["host"] == "bridge.example.invalid"
        body = {"path": str(dest), "passphrase": PHRASE, "review_sha256": preview["review_sha256"], "address": LINK.address}
        call("POST", "/v1/connectors/reconnect-protected", body | {"address": "https://different.example.invalid/"}, status=409)
        assert endpoint.checks == [] and not store.items
        assert call("POST", "/v1/connectors/reconnect-protected", body)["state"] == "connected"
        assert endpoint.checks == [LINK.address]
        log = repr(core.api._log.__dict__)
        assert TOKEN not in log and PHRASE not in log and TOKEN not in repr(preview)
        replay = json.dumps(body).encode()
        headers = sign_request(world.key, CLIENT, "POST", "/v1/connectors/reconnect-protected", replay, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", "/v1/connectors/reconnect-protected", headers, replay)).status == 409
        assert endpoint.checks == [LINK.address]
    finally:
        world.close()


def test_a_restored_connection_keeps_the_scopes_the_owner_allowed_and_a_damaged_choice_allows_nothing(tmp_path):
    hub, _ = _hub(tmp_path, "first", _SyntheticEndpoint())
    hub.link("travel", {"address": LINK.address, "token": TOKEN}, reads=["itineraries"], writes=[])
    file = tmp_path / "narrow.atlasconnection"
    saved = hub.protect_connection("travel", file, PHRASE, owner_active=lambda: True)
    fresh, store = _hub(tmp_path, "second", _SyntheticEndpoint())
    back = fresh.reconnect_protected_connection(file, PHRASE, saved["review_sha256"], LINK.address, owner_active=lambda: True)
    assert back["permitted_reads"] == ["itineraries"] and back["permitted_writes"] == []
    with pytest.raises(CoreError, match="source_denied"):
        fresh.read("travel", "bookings")
    with pytest.raises(CoreError, match="invalid_request"):
        fresh.link("travel", {"address": LINK.address, "token": TOKEN}, reads=["issues"])
    name = "connector-travel"
    store.set(name, store.get(name).replace('"_reads": ["itineraries"]', '"_reads": "itineraries"'))
    with pytest.raises(CoreError, match="source_denied"):
        fresh.read("travel", "itineraries")
