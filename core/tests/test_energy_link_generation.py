"""UC-052: a bridge switch that starts and ends between two watch rounds still requires the owner to review the room labels."""

from __future__ import annotations

import json
from datetime import date

from test_energy_rooms import Store, report

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.energy_rooms import EnergyRooms

FIRST = {"address": "https://first.invalid", "token": "synthetic-one"}
SECOND = {"address": "https://second.invalid", "token": "synthetic-two"}


class Bridge:
    def check(self, credentials):
        return "ok"


def _hub(secrets, kept=None):
    hub = ConnectorHub(ActionGateway(), secrets, {"home": Bridge()}, generation_path=kept)
    hub.verify_all()
    return hub


def _labelled(hub, store):
    rooms = EnergyRooms(store, lambda: hub.link_identity("home"), report, lambda: date(2026, 12, 17))
    current = rooms.read()
    rooms.change(
        {"revision": current["revision"], "review": current["review"], "device": "living", "room": "Living", "reviewed": True, "op": "assign"},
        lambda: True,
    )
    return rooms


def test_a_switch_and_return_between_watch_rounds_requires_review():
    secrets, store = MemorySecrets(), Store()
    hub = _hub(secrets)
    hub.link("home", FIRST)
    rooms = _labelled(hub, store)
    hub.link("home", SECOND)
    hub.link("home", FIRST)  # back again, with no observe() in between
    back = rooms.read()
    assert back["state"] == "review_required" and back["assignments"] == []
    assert [row["room"] for row in back["held_assignments"]] == ["Living"]


def test_an_earlier_link_record_put_back_after_a_switch_still_requires_review_after_a_restart(tmp_path):
    """The very same link record returns (for example a restored key store): its binding is unchanged, the persisted generation is not."""
    secrets, store, kept = MemorySecrets(), Store(), tmp_path / "connector-generations.json"
    hub = _hub(secrets, kept)
    hub.link("home", FIRST)
    _labelled(hub, store)
    record, binding = secrets.items["connector-home"], hub.watcher_binding("home")
    hub.link("home", SECOND)
    secrets.set("connector-home", record)
    restarted = _hub(secrets, kept)
    assert restarted.watcher_binding("home") == binding
    rooms = EnergyRooms(store, lambda: restarted.link_identity("home"), report, lambda: date(2026, 12, 17))
    assert rooms.read()["state"] == "review_required"


def test_the_kept_count_survives_a_disconnect_and_holds_counts_only(tmp_path):
    secrets, kept = MemorySecrets(), tmp_path / "connector-generations.json"
    hub = _hub(secrets, kept)
    hub.link("home", FIRST)
    hub.unlink("home")
    assert secrets.items == {} and json.loads(kept.read_text()) == {"home": 1} and hub.link_identity("home") is None
    hub.link("home", FIRST)
    assert hub.link_identity("home") == f"{hub.watcher_binding('home')}#2"


def test_a_damaged_count_requires_review_and_never_matches_earlier_labels(tmp_path):
    secrets, store, kept = MemorySecrets(), Store(), tmp_path / "connector-generations.json"
    hub = _hub(secrets, kept)
    hub.link("home", FIRST)
    rooms = _labelled(hub, store)
    kept.write_text("not json")
    assert rooms.read()["state"] == "review_required"


def test_a_link_saved_before_generations_were_counted_keeps_its_plain_binding():
    secrets = MemorySecrets()
    secrets.set("connector-home", '{"address": "https://first.invalid", "token": "synthetic-one", "_link": "abc123"}')
    hub = _hub(secrets)
    assert hub.link_identity("home") == "abc123"
