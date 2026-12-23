"""PR #8 reviewer ledger, open items in core/src/atlas_core/api.py: delivery and write-time authority checks.

Each test reproduces one ledger item with synthetic data only. Positive controls show the protected bytes are sent while authority holds;
the negative assertions show nothing protected is sent after withdrawal. No real owner data and no Mac.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from conftest import KEY, World
from test_api import Harness
from test_briefing_watchers import Sources
from test_domains import DomainWorld
from test_occasions_routes import _setup as _occasion_setup

from atlas_core.api import CoreApi, Request
from atlas_core.briefing import BriefingService, briefing_id
from atlas_core.events import SafeLog
from atlas_core.identity import ClientRegistry, sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

CLIENT = "client-mac-0001"
NOTE = "SYNTHETIC_MEDICATION_NOTE_L63"
ISSUE_TITLE = "SYNTHETIC_PRIVATE_ISSUE_L64"
FINANCE_AMOUNT = "SYNTHETIC_FINANCE_AMOUNT_L65"


# L63 (P1, api.py:1210-1217): a Health reply prepared while granted is withdrawn before for_delivery.
def test_l63_medication_note_is_not_delivered_when_health_grant_is_withdrawn_before_delivery(tmp_path):
    world = DomainWorld(tmp_path)
    store = RecordStore(tmp_path / "health.sqlite", KEY + "l63", frozenset({"health"}))
    world.sources["health"] = StoredRecords(store, "health")
    core = world.build()
    try:

        def signed(verb, path, body=None):
            data = b"" if body is None else json.dumps(body).encode()
            headers = sign_request(world.key, CLIENT, verb, path, data, world.clock(), version="1.1")
            return Request(verb, path, headers, data)

        world.enable(core, "health")
        entry = {"id": "l63-med-1", "name": "Synthetic label", "recorded_at": "2026-10-12T08:00:00Z", "note": NOTE}
        assert core.api.handle(signed("POST", "/v1/health/medication-log", entry)).status == 200
        reply = core.api.handle(signed("GET", "/v1/health/medication-log"))
        assert reply.status == 200 and NOTE.encode() in reply.body  # positive control: granted at serialization
        core.designation.withdraw("health", "l63-withdraw-before-delivery")
        sent = reply.for_delivery()
        assert NOTE.encode() not in sent.body
        assert sent.status != 200
    finally:
        world.close()
        store.close()


# L64 (P1, api.py:1908-1914): a GitHub issue report prepared while connected is delivered after disconnect.
class _GitHubPort:
    def __init__(self) -> None:
        self.binding: str | None = "binding-1"

    def watcher_binding(self, connector: str) -> str | None:
        return self.binding if connector == "github_work" else None

    def github_issues(self) -> dict:
        return {
            "state": "available",
            "repository": "synthetic/repo",
            "issues": [{"number": 1, "title": ISSUE_TITLE, "title_shortened": False, "state": "open", "updated_at": "2026-12-17T17:00:00Z"}],
            "more": False,
        }


def test_l64_github_issue_report_is_not_delivered_after_connector_disconnect(tmp_path):
    registry = ClientRegistry()
    registry.register(CLIENT, _public_key(), owner=True)
    port = _GitHubPort()
    api = CoreApi(None, registry, SafeLog(lambda _line: None), lambda: datetime(2026, 12, 17, tzinfo=UTC), connectors=port)
    reply = api._github_issues(Request("GET", "/v1/work/github-issues", {}, b""), CLIENT)
    assert reply.status == 200 and ISSUE_TITLE.encode() in reply.body  # positive control
    port.binding = None  # disconnected between serialization and the transport
    sent = reply.for_delivery()
    assert ISSUE_TITLE.encode() not in sent.body
    assert json.loads(sent.body)["state"] == "unavailable"


def _public_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.generate().public_key()


# L65 (P1, api.py:2317-2339): a briefing reply is built after Finance authority was withdrawn; nothing may be delivered.
def test_l65_briefing_is_refused_when_finance_authority_is_withdrawn_before_the_request(tmp_path):
    world = World(tmp_path, [])
    owner = Harness(world)
    store = tmp_path / "briefing-store"
    store.mkdir()
    service = BriefingService(store, Sources().bundle(), world.clock, tz=UTC)
    owner.api._briefing = service
    world.clock.now = datetime(2026, 11, 20, 7, 0, tzinfo=UTC)
    service.set_schedule({"schedule": {"cadence": "daily", "hour": 7, "minute": 30}})
    world.clock.now = datetime(2026, 11, 20, 7, 30, tzinfo=UTC)
    assert service.tick() == briefing_id("2026-11-20")
    finance_granted = {"value": False}  # the Finance grant was withdrawn before the owner asked

    def authority():
        def current() -> bool:
            return finance_granted["value"]  # a snapshot taken at request time: withdrawn, so no briefing may leave

        return current

    owner.api._briefing_authority = authority
    reply = owner.call("GET", "/v1/briefing", version="1.1")
    sent = reply.for_delivery()
    assert sent.status != 200 and briefing_id("2026-11-20").encode() not in sent.body
    assert FINANCE_AMOUNT.encode() not in sent.body


# L76 (P2, api.py:2411-2416): an owner revoked during an occasion write must not save it.
def test_l76_occasion_is_not_saved_when_owner_is_revoked_inside_the_write(tmp_path, monkeypatch):
    owner, _phone, store = _occasion_setup(tmp_path)
    try:
        cls = type(owner.api)
        real = cls._active_local_owner
        calls = {"n": 0}

        def revoked_from_third_check(self, client):
            calls["n"] += 1  # 1 route check, 2 pre-write check, 3+ the owner-checked store write
            return real(self, client) if calls["n"] < 3 else False

        monkeypatch.setattr(cls, "_active_local_owner", revoked_from_third_check)
        status, _body = owner.json("POST", "/v1/occasions/date", {"person": "Sam", "kind": "birthday", "on": "2026-12-01", "yearly": True}, version="1.1")
        assert status == 403
        assert store.search("", category="commitment", limit=None)["items"] == []
    finally:
        store.close()
