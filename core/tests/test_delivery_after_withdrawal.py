"""R10 delivery-time guards: a linked GitHub issue report and a briefing reply are re-checked at the transport, just before bytes are sent.

If the connector binding changes between serialization and delivery, the GitHub report is replaced by the fixed "unavailable" report. If the owner
or the briefing authority is withdrawn between building a briefing reply and delivering it, no briefing bytes are sent. Synthetic data only."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from conftest import World
from test_api import Harness
from test_briefing_watchers import Sources

from atlas_core.briefing import BriefingService, briefing_id

UNAVAILABLE = {"state": "unavailable", "repository": None, "issues": [], "more": False}
AVAILABLE = {
    "state": "available",
    "repository": "TestOrg/fictional-app",
    "issues": [{"number": 8, "title": "Synthetic issue", "title_shortened": False, "state": "open", "updated_at": "2026-12-17T17:00:00Z"}],
    "more": False,
}


class LinkedPort:
    """A synthetic connectors port: one GitHub link whose binding the test can change, as a disconnect or relink would."""

    def __init__(self, binding: str | None) -> None:
        self.binding = binding

    def watcher_binding(self, connector_id: str) -> str | None:
        return self.binding

    def github_issues(self) -> dict:
        return json.loads(json.dumps(AVAILABLE))


def _github_harness(tmp_path, binding: str | None = "link-1"):
    world = World(tmp_path, [])
    owner = Harness(world)
    port = LinkedPort(binding)
    owner.api._connectors = port
    return world, owner, port


def test_a_github_report_built_for_a_link_is_delivered_when_that_link_is_still_bound(tmp_path):
    _world, owner, _port = _github_harness(tmp_path)
    reply = owner.call("GET", "/v1/work/github-issues", version="1.1")
    assert reply.status == 200 and b"Synthetic issue" in reply.body
    sent = reply.for_delivery()
    assert sent.status == 200 and json.loads(sent.body) == AVAILABLE  # positive control: an unchanged binding delivers the report


@pytest.mark.parametrize("relinked_to", ["link-2", None], ids=["relinked_to_another_account", "disconnected"])
def test_a_github_report_whose_binding_changes_before_delivery_sends_the_unavailable_report_not_the_stale_one(tmp_path, relinked_to):
    _world, owner, port = _github_harness(tmp_path)
    reply = owner.call("GET", "/v1/work/github-issues", version="1.1")
    assert reply.status == 200 and b"Synthetic issue" in reply.body
    port.binding = relinked_to  # the link changes after the report was serialized and before the transport sends it
    sent = reply.for_delivery()
    assert sent.status == 200 and json.loads(sent.body) == UNAVAILABLE
    assert b"Synthetic issue" not in sent.body and b"TestOrg" not in sent.body


def test_a_github_report_built_then_owner_revoked_before_delivery_sends_only_the_unavailable_report(tmp_path, monkeypatch):
    _world, owner, _port = _github_harness(tmp_path)
    reply = owner.call("GET", "/v1/work/github-issues", version="1.1")
    assert reply.status == 200 and b"Synthetic issue" in reply.body
    monkeypatch.setattr(type(owner.api), "_active_local_owner", lambda self, client: False)  # owner withdrawn after serialization
    sent = reply.for_delivery()
    assert sent.status == 200 and json.loads(sent.body) == UNAVAILABLE
    assert b"Synthetic issue" not in sent.body


@pytest.mark.parametrize("relinked_to", ["link-2", None], ids=["relinked_to_another_account", "disconnected"])
def test_a_github_report_whose_binding_changes_before_delivery_never_sends_the_stale_issues(tmp_path, relinked_to):
    _world, owner, port = _github_harness(tmp_path)
    reply = owner.call("GET", "/v1/work/github-issues", version="1.1")
    port.binding = relinked_to
    sent = reply.for_delivery()
    assert b"Synthetic issue" not in sent.body and b"TestOrg" not in sent.body  # no stale bytes, whatever status the refusal carries


def test_a_github_report_built_then_owner_revoked_before_delivery_never_sends_the_stale_issues(tmp_path, monkeypatch):
    _world, owner, _port = _github_harness(tmp_path)
    reply = owner.call("GET", "/v1/work/github-issues", version="1.1")
    monkeypatch.setattr(type(owner.api), "_active_local_owner", lambda self, client: False)
    sent = reply.for_delivery()
    assert sent.status == 200 and b"Synthetic issue" not in sent.body
    assert json.loads(sent.body) == {
        "state": "unavailable",
        "repository": None,
        "issues": [],
        "more": False,
    }  # the route's own fallback, never the stale report


def _briefing_harness(tmp_path):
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
    return world, owner


def test_a_briefing_reply_is_delivered_while_the_owner_is_still_active(tmp_path):
    _world, owner = _briefing_harness(tmp_path)
    reply = owner.call("GET", "/v1/briefing", version="1.1")
    assert reply.status == 200 and json.loads(reply.body)["latest"]["id"] == briefing_id("2026-11-20")
    sent = reply.for_delivery()
    assert sent.status == 200 and sent.body == reply.body  # positive control


def test_a_briefing_reply_built_then_owner_revoked_before_delivery_sends_no_briefing_bytes(tmp_path, monkeypatch):
    _world, owner = _briefing_harness(tmp_path)
    reply = owner.call("GET", "/v1/briefing", version="1.1")
    assert reply.status == 200 and briefing_id("2026-11-20").encode() in reply.body
    monkeypatch.setattr(type(owner.api), "_active_local_owner", lambda self, client: False)  # revoked after build, before delivery
    sent = reply.for_delivery()
    assert sent.status == 403 and briefing_id("2026-11-20").encode() not in sent.body and b"Dentist" not in sent.body


def test_a_briefing_reply_whose_briefing_authority_is_withdrawn_before_delivery_sends_no_briefing_bytes(tmp_path):
    _world, owner = _briefing_harness(tmp_path)
    checks = []

    def authority():
        def current() -> bool:
            checks.append(1)
            return len(checks) <= 1  # granted when the reply is built, withdrawn by the time it is delivered

        return current

    owner.api._briefing_authority = authority
    reply = owner.call("GET", "/v1/briefing", version="1.1")
    assert reply.status == 200 and briefing_id("2026-11-20").encode() in reply.body and len(checks) == 1
    sent = reply.for_delivery()
    assert len(checks) == 2
    assert sent.status == 403 and briefing_id("2026-11-20").encode() not in sent.body
