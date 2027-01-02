"""Itinerary moves and collision resolution on the Travel workspace (SCR-05): synthetic fixture trip only, no bookings or fares."""

import json
import re

import atlas_core_link
import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld
from test_travel_workspace_complete import SignedLocal
from test_web_independent_workspaces import LocalSite

from atlas_core.travel_itinerary import conflicts, moved, placed_after_previous, validate_wire

TRIP_START, TRIP_END = "2026-12-29T08:00+01:00", "2026-12-31T20:00+01:00"


def _rows():
    return [
        {"id": "train", "title": "Train", "place": "Station", "starts": "2026-12-29T09:00+01:00", "ends": "2026-12-29T10:00+01:00", "buffer_minutes": 0},
        {"id": "hotel", "title": "Hotel", "place": "Address", "starts": "2026-12-29T10:05+01:00", "ends": "2026-12-29T11:00+01:00", "buffer_minutes": 20},
    ]


def test_a_move_keeps_duration_and_offset_and_is_only_a_listed_step():
    rows = _rows()
    later = moved(rows, "hotel", 60)
    assert later[1]["starts"] == "2026-12-29T11:05:00+01:00" and later[1]["ends"] == "2026-12-29T12:00:00+01:00"
    assert rows[1]["starts"] == "2026-12-29T10:05+01:00"  # the input is not changed
    with pytest.raises(ValueError):
        moved(rows, "hotel", 7)
    with pytest.raises(ValueError):
        moved(rows, "missing", 15)


def test_settling_a_collision_places_the_stop_after_the_previous_end_plus_its_buffer():
    rows = _rows()
    assert conflicts(rows) == [{"first": "train", "second": "hotel", "kind": "transfer_buffer"}]
    settled = placed_after_previous(rows, "hotel")
    assert settled[1]["starts"] == "2026-12-29T10:20:00+01:00" and settled[1]["ends"] == "2026-12-29T11:15:00+01:00"
    assert conflicts(validate_wire(json.dumps(settled), TRIP_START, TRIP_END)) == []
    with pytest.raises(ValueError):
        placed_after_previous(settled, "train")  # no earlier stop
    with pytest.raises(ValueError):
        placed_after_previous(settled, "hotel")  # nothing to resolve any more


def test_moving_a_stop_into_another_creates_a_visible_overlap_and_a_move_outside_the_trip_is_refused():
    rows = validate_wire(json.dumps(moved(_rows(), "train", 60)), TRIP_START, TRIP_END)
    assert {"first": "train", "second": "hotel", "kind": "overlap"} in conflicts(rows)
    early = moved(_rows(), "train", -60)
    assert early[0]["starts"] == "2026-12-29T08:00:00+01:00"
    with pytest.raises(ValueError):
        validate_wire(json.dumps(moved(early, "train", -60)), TRIP_START, TRIP_END)


def test_the_workspace_moves_and_settles_stops_then_refuses_an_outside_move(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    local = LocalSite(tmp_path / "web")
    link = atlas_core_link.CoreLink(SignedLocal(owner))
    local.site.core_link = link
    local.site.core_fetch, local.site.core_post = link.fetch, link.post
    try:
        local.call("POST", "/travel/new", {"title": "Fixture moves", "starts": TRIP_START, "ends": TRIP_END})
        trip = owner("GET", "/v1/records/travel")["records"][0]

        def edit(version, nonce, **fields):
            base = {"trip": trip["id"], "version": str(version), "nonce": nonce * 32}
            return local.call("POST", "/travel/itinerary", {**base, **fields})[1]

        def current():
            return owner("GET", "/v1/records/travel")["records"][0]

        def stop(title, start, end, buffer, nonce, version):
            return edit(
                version,
                nonce,
                operation="save",
                title=title,
                place="Fixture address",
                starts="2026-12-29T" + start,
                ends="2026-12-29T" + end,
                buffer_minutes=str(buffer),
            )

        assert b"Trip stop saved" in stop("Train", "09:00+01:00", "10:00+01:00", 0, "a", 1)
        assert b"Trip stop saved" in stop("Hotel", "10:05+01:00", "11:00+01:00", 20, "b", 2)
        assert b"Trip stop saved" in edit(3, "c", operation="settle", entry=_id(current(), "Hotel"))
        hotel = next(row for row in json.loads(current()["fields"]["itinerary_plan"]) if row["title"] == "Hotel")
        assert hotel["starts"] == "2026-12-29T10:20:00+01:00" and hotel["ends"] == "2026-12-29T11:15:00+01:00"
        assert current()["version"] == 4
        html = edit(4, "d", operation="shift", minutes="60", entry=_id(current(), "Train"))
        html = local.call("GET", f"/travel?trip={trip['id']}")[1]
        assert b"Train and Hotel overlap" in html and current()["version"] == 5
        assert b"Trip stop saved" in edit(5, "e", operation="shift", minutes="-60", entry=_id(current(), "Train"))
        assert current()["version"] == 6
        assert b"Stop not changed" in edit(6, "f", operation="shift", minutes="7", entry=_id(current(), "Train"))
        assert b"Stop not changed" in edit(6, "g", operation="settle", entry=_id(current(), "Train"))
        assert b"Trip changed" in edit(4, "h", operation="shift", minutes="15", entry=_id(current(), "Train"))
        assert b"Trip stop saved" in edit(6, "i", operation="shift", minutes="-60", entry=_id(current(), "Train"))
        assert b"Stop not changed" in edit(7, "j", operation="shift", minutes="-60", entry=_id(current(), "Train"))
        assert current()["version"] == 7
        train = next(row for row in json.loads(current()["fields"]["itinerary_plan"]) if row["title"] == "Train")
        assert train["starts"] == "2026-12-29T08:00:00+01:00"
    finally:
        local.close()
        world.close()


def _id(record, title):
    return next(row["id"] for row in json.loads(record["fields"]["itinerary_plan"]) if row["title"] == title)


def test_the_panel_offers_moves_and_a_settle_button_only_for_a_conflict():
    from atlas_trip_workspace import panel

    trip = {"id": "trip-x", "version": 3, "fields": {"starts": TRIP_START, "ends": TRIP_END, "itinerary_plan": json.dumps(_rows())}}
    page = panel(trip)
    assert "Move 15 min later" in page and "Move after Train" in page
    assert len(re.findall(r"value='shift'", page)) == 4
    clear = dict(trip, fields=dict(trip["fields"], itinerary_plan=json.dumps(moved(_rows(), "hotel", 60))))
    assert "Move after" not in panel(clear) and "No overlaps" in panel(clear)
