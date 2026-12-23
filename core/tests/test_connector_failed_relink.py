"""CON-02 (PR #8 comment 7988655889): a failed or invalid relink revokes the earlier link's read and watch authority at once and never restores it.

Synthetic data only: loopback address and placeholder tokens. No network: the adapter is a fake."""

from __future__ import annotations

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError

ADDRESS = "http://127.0.0.1:9100/atlas"
GOOD_TOKEN = "synthetic-previous-token"
BAD_TOKEN = "synthetic-invalid-token"


class TokenAdapter:
    """Accepts only GOOD_TOKEN. Reads return a marker so a leaked read is visible."""

    def check(self, credentials):
        return "ok" if credentials.get("token") == GOOD_TOKEN else "unauthorised"

    def read(self, scope, credentials):
        return {"previous": True, "scope": scope}

    def act(self, action, payload, credentials):
        raise OSError("act_failed")


class RecordingStop:
    def __init__(self) -> None:
        self.stopped: list[str] = []

    def __call__(self, connector_id: str) -> None:
        self.stopped.append(connector_id)


def _hub(stop: RecordingStop | None = None) -> tuple[ConnectorHub, MemorySecrets]:
    secrets = MemorySecrets()
    hub = ConnectorHub(ActionGateway(), secrets, {"work": TokenAdapter()}, stop_watch=stop, owner_is_active=lambda _: True)
    return hub, secrets


def _linked_then_failed_relink():
    stop = RecordingStop()
    hub, secrets = _hub(stop)
    first = hub.link("work", {"address": ADDRESS, "token": GOOD_TOKEN})
    assert first["state"] == "connected"
    assert hub.may_watch("work") is True
    assert hub.read("work", "tasks") == {"previous": True, "scope": "tasks"}
    second = hub.link("work", {"address": ADDRESS, "token": BAD_TOKEN})
    return hub, secrets, stop, second


def test_failed_relink_revokes_watch_authority():
    hub, _secrets, _stop, second = _linked_then_failed_relink()
    assert second["state"] == "not_connected"
    assert second["problem"] == "unauthorised"
    assert hub.may_watch("work") is False


def test_failed_relink_blocks_reads_of_previous_credential():
    hub, _secrets, _stop, _second = _linked_then_failed_relink()
    with pytest.raises(CoreError):
        hub.read("work", "tasks")


def test_failed_relink_does_not_report_connected():
    hub, _secrets, _stop, _second = _linked_then_failed_relink()
    listed = {c["id"]: c for c in hub.listing()["connectors"]}["work"]
    assert listed["state"] != "connected"
    assert listed["state"] == "not_connected"
    with pytest.raises(CoreError):
        hub.check("work")


def test_failed_relink_deletes_previous_credential_and_stops_watchers():
    _hub_unused, secrets, stop, _second = _linked_then_failed_relink()
    assert secrets.get("connector-work") is None
    assert "work" in stop.stopped


def test_failed_relink_is_not_restored_by_later_verification():
    hub, _secrets, _stop, _second = _linked_then_failed_relink()
    hub.verify_all()
    assert hub.may_watch("work") is False
    with pytest.raises(CoreError):
        hub.read("work", "tasks")


def test_successful_relink_after_failure_works_again():
    hub, _secrets, _stop, _second = _linked_then_failed_relink()
    again = hub.link("work", {"address": ADDRESS, "token": GOOD_TOKEN})
    assert again["state"] == "connected"
    assert hub.may_watch("work") is True
    assert hub.read("work", "tasks") == {"previous": True, "scope": "tasks"}


def test_successful_relink_keeps_authority():
    stop = RecordingStop()
    hub, _secrets = _hub(stop)
    hub.link("work", {"address": ADDRESS, "token": GOOD_TOKEN})
    relinked = hub.link("work", {"address": ADDRESS, "token": GOOD_TOKEN})
    assert relinked["state"] == "connected"
    assert hub.may_watch("work") is True
