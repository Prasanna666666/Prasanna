"""GET /v1/sources: one row per source the owner can connect, from the grant state and each connector's own state.

Synthetic data only. The pure cases use SourceFacts directly; the route cases run through CoreApi with an enrolled owner, an enrolled
paired phone, a revoked paired phone and an unknown device. No path, token, key or client id may appear in any response.
"""

from __future__ import annotations

import json

import pytest
from conftest import World, grant, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core import contracts
from atlas_core.api import CoreApi, Request
from atlas_core.devices import CoreIdentity, DeviceDirectory
from atlas_core.identity import ClientRegistry
from atlas_core.operations import DeviceOperations
from atlas_core.rules import load_rules
from atlas_core.sources_list import SourceFacts, build_sources

OWNER = "owner-mac-0001"
PHONE = "owner-phone-0001"
REVOKED = "owner-tablet-0002"
UNKNOWN = "unknown-device-0001"
SECRET = "synthetic-token-7f3a9c"  # planted in no fact; the response must never carry any secret-looking value
TABLE = load_rules().connectable_sources
EXPECTED_IDS = ["documents", "photos", "finance", "health", "travel", "mail", "mail_attachments", "calendar", "notes", "weather"]


def build(facts: SourceFacts) -> dict:
    return build_sources(facts, TABLE)


def _row(payload: dict, source_id: str) -> dict:
    return next(r for r in payload["sources"] if r["id"] == source_id)


def test_every_source_appears_exactly_once_in_order():
    payload = build(SourceFacts())
    assert [r["id"] for r in payload["sources"]] == EXPECTED_IDS == [s["id"] for s in TABLE]
    assert len(payload["sources"]) == len({r["id"] for r in payload["sources"]})


def test_a_granted_source_is_connected_with_no_action():
    facts = SourceFacts(granted=frozenset({"documents"}), offered=frozenset({"documents"}))
    row = _row(build(facts), "documents")
    assert (row["status"], row["action"]) == ("connected", None)


def test_a_source_with_no_grant_is_not_connected_and_its_action_is_allow():
    facts = SourceFacts(offered=frozenset({"photos", "notes"}))
    for source_id in ("photos", "notes"):
        row = _row(build(facts), source_id)
        assert (row["status"], row["action"]) == ("not_connected", "allow"), source_id


def test_gmail_without_a_client_file_is_blocked_and_says_what_it_needs():
    facts = SourceFacts(granted=frozenset({"mail"}), offered=frozenset({"mail"}), gmail="not_configured")
    row = _row(build(facts), "mail")
    assert row["status"] == "blocked"
    assert row["detail"] == "Needs your Google client file."


def test_gmail_is_connected_only_with_a_grant_and_a_held_token():
    held = SourceFacts(granted=frozenset({"mail"}), offered=frozenset({"mail"}), gmail="connected")
    assert (_row(build(held), "mail")["status"], _row(build(held), "mail")["action"]) == ("connected", None)
    no_token = SourceFacts(granted=frozenset({"mail"}), offered=frozenset({"mail"}), gmail="not_connected")
    assert (_row(build(no_token), "mail")["status"], _row(build(no_token), "mail")["action"]) == ("not_connected", "connect")
    no_grant = SourceFacts(offered=frozenset({"mail"}), gmail="connected")
    assert (_row(build(no_grant), "mail")["status"], _row(build(no_grant), "mail")["action"]) == ("not_connected", "allow")


def test_weather_follows_the_saved_settings_and_travel_waits_for_a_trip():
    assert _row(build(SourceFacts(weather_configured=True)), "weather")["status"] == "connected"
    weather = _row(build(SourceFacts()), "weather")
    assert (weather["status"], weather["action"]) == ("needs_setup", "setup")
    travel = _row(build(SourceFacts()), "travel")
    assert (travel["status"], travel["action"]) == ("needs_setup", "setup")


def test_a_deferred_source_is_blocked_with_no_action():
    row = _row(build(SourceFacts(deferred=frozenset({"mail_attachment"}))), "mail_attachments")
    assert (row["status"], row["action"]) == ("blocked", None)


def test_every_row_is_a_short_plain_sentence_under_the_contract_and_has_no_path_or_secret():
    combos = [
        SourceFacts(),
        SourceFacts(
            granted=frozenset({"documents", "mail", "calendar"}),
            offered=frozenset({"documents", "mail", "calendar", "photos"}),
            gmail="connected",
            weather_configured=True,
        ),
        SourceFacts(offered=frozenset({"mail", "photos"}), gmail="waiting", deferred=frozenset({"mail_attachment"})),
        SourceFacts(granted=frozenset({"mail"}), gmail="unavailable"),
    ]
    for facts in combos:
        payload = build(facts)
        contracts.validate("SourcesList", payload, "1.1")
        text = json.dumps(payload)
        assert "/" not in text and "\\" not in text and SECRET not in text and "gmail_client" not in text
        for row in payload["sources"]:
            assert len(row["detail"].split()) < 12, row["detail"]
            assert len(row["explain_next"].split()) < 16, row["explain_next"]


class Rig:
    """An enrolled owner, a paired phone, a revoked paired phone and an unknown device, with the sources facts injected."""

    def __init__(self, tmp_path, facts: SourceFacts) -> None:
        self.w = World(tmp_path, [grant("documents")])
        self.registry = ClientRegistry()
        self.keys = {c: Ed25519PrivateKey.generate() for c in (OWNER, PHONE, REVOKED, UNKNOWN)}
        self.registry.register(OWNER, self.keys[OWNER].public_key(), owner=True)
        identity = CoreIdentity(tmp_path / "identity.key")
        self.directory = DeviceDirectory(self.registry, identity, tmp_path / "devices.json", clock=self.w.clock)
        devices = DeviceOperations(self.directory, identity.public_key, identity.sign_reply)
        self.api = CoreApi(self.w.service, self.registry, self.w.log, self.w.clock, check_responses=True, devices=devices, sources_status=lambda: build(facts))
        for device, label in ((PHONE, "Phone"), (REVOKED, "Tablet")):
            offer = self.directory.open_offer(OWNER)
            self.directory.pair(offer.code, device, label, self.keys[device].public_key(), f"nonce-{device}")
        self.directory.revoke(OWNER, REVOKED)

    def get(self, client: str):
        target = "/v1/sources"
        headers = signed(self.keys[client], "GET", target, b"", self.w.clock(), client=client, version="1.1")
        headers["x-atlas-api-version"] = "1.1"
        response = self.api.handle(Request("GET", target, headers, b""))
        return response.status, (json.loads(response.body) if response.body and response.stream is None else {}), response.body


@pytest.fixture
def rig(tmp_path) -> Rig:
    facts = SourceFacts(granted=frozenset({"documents"}), offered=frozenset({"documents", "photos"}), gmail="not_connected", weather_configured=True)
    return Rig(tmp_path, facts)


def test_the_owner_and_the_paired_phone_get_the_same_valid_rows(rig):
    owner_status, owner_body, _ = rig.get(OWNER)
    phone_status, phone_body, _ = rig.get(PHONE)
    assert (owner_status, phone_status) == (200, 200)
    assert owner_body == phone_body
    contracts.validate("SourcesList", owner_body, "1.1")
    assert [r["id"] for r in owner_body["sources"]] == EXPECTED_IDS
    assert _row(owner_body, "documents")["status"] == "connected"
    assert (_row(owner_body, "photos")["status"], _row(owner_body, "photos")["action"]) == ("not_connected", "allow")


def test_a_revoked_paired_device_is_refused(rig):
    status, body, _ = rig.get(REVOKED)
    assert (status, body.get("code")) == (403, "forbidden")


def test_an_unknown_device_is_refused(rig):
    status, body, _ = rig.get(UNKNOWN)
    assert status in (401, 403) and body.get("code") in ("unauthenticated", "forbidden")


def test_no_path_secret_or_key_appears_in_any_response(rig, tmp_path):
    _, _, raw = rig.get(OWNER)
    text = raw.decode("utf-8")
    assert str(tmp_path) not in text and "/" not in text.replace("/v1", "") and SECRET not in text
    assert "client_id" not in text and "gmail_client" not in text and "token" not in text.lower()
    assert "key" not in {k.lower() for row in json.loads(text)["sources"] for k in row}
