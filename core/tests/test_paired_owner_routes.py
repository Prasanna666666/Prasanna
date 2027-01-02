"""PAIR-OWNER (27 Dec 2026): the owner's own enrolled, unrevoked paired device may use the owner routes it is opened for (briefing, pending approvals and their review and approval,
model choice and list, consent, connector listing, and the review and the library, finance, health, photo and energy summaries). An unknown or revoked device is refused, a paired device
is never an owner, and every other owner route stays owner-only. Synthetic data only."""

from __future__ import annotations

import json

import pytest
from conftest import World, grant, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.actions import ActionGateway
from atlas_core.api import CoreApi, Request
from atlas_core.devices import CoreIdentity, DeviceDirectory
from atlas_core.identity import ClientRegistry
from atlas_core.operations import DeviceOperations, Operations

pytestmark = pytest.mark.criterion(14)

OWNER = "owner-mac-0001"
PHONE = "owner-phone-0001"
OTHER_PHONE = "owner-tablet-0002"
UNKNOWN = "unknown-device-0001"

# Owner routes the paired phone may use (method, target, body) and the owner-only routes it may not.
OPENED = [
    ("GET", "/v1/actions/pending", None),
    ("POST", "/v1/actions/pending/review", {"approval_id": "a" * 24}),
    ("GET", "/v1/model-choice", None),
    ("GET", "/v1/consent", None),
    ("GET", "/v1/connectors", None),
    ("GET", "/v1/review", None),
    ("GET", "/v1/finance/summary", None),
    ("GET", "/v1/health/summary", None),
    ("GET", "/v1/home/energy", None),
    ("GET", "/v1/photos/timeline?month=2026-11", None),
]
KEPT_OWNER_ONLY = [
    ("GET", "/v1/devices", None),
    ("POST", "/v1/actions/decisions", {"query": "x"}),
    ("POST", "/v1/devices/revoke", {"device_id": OTHER_PHONE}),
]


class ModelChoice:
    """Synthetic model choice: Auto, and one eligible local model."""

    def __init__(self) -> None:
        self.choice = "auto"

    def get(self) -> str:
        return self.choice

    def set(self, choice: str) -> None:
        self.choice = choice

    def eligible(self) -> list[dict[str, str]]:
        return [{"model_id": "synthetic-local-1", "role": "primary", "runtime": "stub"}]


class Consent:
    """Synthetic consent state: no source granted yet."""

    def state(self) -> dict:
        return {
            "grants": [],
            "sources": [],
            "explanation": {"local_processing": "on_device", "internet_use": "only_when_asked", "source_access": "per_source_grant"},
        }


class Connectors:
    """Synthetic connector listing with no connectors connected."""

    def listing(self) -> dict:
        return {"connectors": []}

    def watcher_binding(self, connector: str) -> None:
        return None

    def home_energy(self, *_change_at) -> dict:
        return {"status": "unavailable", "summary": None}


class Rig:
    def __init__(self, tmp_path) -> None:
        self.w = World(tmp_path, [grant("documents")])
        self.registry = ClientRegistry()
        self.keys = {c: Ed25519PrivateKey.generate() for c in (OWNER, PHONE, OTHER_PHONE, UNKNOWN)}
        self.registry.register(OWNER, self.keys[OWNER].public_key(), owner=True)
        identity = CoreIdentity(tmp_path / "identity.key")
        self.directory = DeviceDirectory(self.registry, identity, tmp_path / "devices.json", clock=self.w.clock)
        devices = DeviceOperations(self.directory, identity.public_key, identity.sign_reply)
        self.api = CoreApi(
            self.w.service,
            self.registry,
            self.w.log,
            self.w.clock,
            check_responses=True,
            devices=devices,
            ops=Operations(ActionGateway(), None),
            model_choice=ModelChoice(),
            connectors=Connectors(),
            consent=Consent(),
        )
        offer = self.directory.open_offer(OWNER)
        self.directory.pair(offer.code, PHONE, "Phone", self.keys[PHONE].public_key(), "nonce-phone")
        offer = self.directory.open_offer(OWNER)
        self.directory.pair(offer.code, OTHER_PHONE, "Tablet", self.keys[OTHER_PHONE].public_key(), "nonce-tablet")

    def call(self, client: str, method: str, target: str, body: dict | None = None):
        raw = json.dumps(body).encode() if body is not None else b""
        headers = signed(self.keys[client], method, target, raw, self.w.clock(), client=client, version="1.1")
        headers["x-atlas-api-version"] = "1.1"
        response = self.api.handle(Request(method, target, headers, raw))
        return response.status, (json.loads(response.body) if response.body and response.stream is None else {})


@pytest.fixture
def rig(tmp_path) -> Rig:
    return Rig(tmp_path)


def test_an_enrolled_paired_device_reaches_each_opened_owner_route_as_the_owner_does(rig):
    for method, target, body in OPENED:
        owner_status, owner_body = rig.call(OWNER, method, target, body)
        phone_status, phone_body = rig.call(PHONE, method, target, body)
        assert owner_status != 403, target
        assert phone_status == owner_status, target
        assert phone_body == owner_body, target


def test_a_paired_device_is_still_refused_the_owner_only_routes_and_is_never_an_owner(rig):
    for method, target, body in KEPT_OWNER_ONLY:
        status, error = rig.call(PHONE, method, target, body)
        assert (status, error.get("code")) == (403, "forbidden"), target
    assert rig.registry.is_owner(PHONE) is False
    assert rig.call(OWNER, "GET", "/v1/devices")[0] == 200


def test_a_revoked_device_is_refused_every_opened_route(rig):
    rig.directory.revoke(OWNER, OTHER_PHONE)
    for method, target, body in OPENED:
        status, error = rig.call(OTHER_PHONE, method, target, body)
        assert (status, error.get("code")) == (403, "forbidden"), target
    assert rig.directory.is_paired_owner_device(OTHER_PHONE) is False
    assert rig.call(PHONE, "GET", "/v1/actions/pending")[0] == 200


def test_an_unknown_device_is_refused_every_opened_route(rig):
    for method, target, body in OPENED:
        status, error = rig.call(UNKNOWN, method, target, body)
        assert status in (401, 403) and error.get("code") in ("unauthenticated", "forbidden"), target
    assert rig.directory.is_paired_owner_device(UNKNOWN) is False


def test_only_an_enrolled_unrevoked_paired_device_counts_as_the_owners(rig):
    assert rig.directory.is_paired_owner_device(PHONE) is True
    assert rig.directory.is_paired_owner_device(OWNER) is False
    assert rig.directory.is_paired_owner_device(UNKNOWN) is False
