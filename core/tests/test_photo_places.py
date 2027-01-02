"""Photos with GPS grouped by place, on synthetic photos only: no real photo, file or coordinate. Grouping and naming are local; no outside
request is made, and the local model (when given) sees counts and dates only."""

from __future__ import annotations

import socket
from datetime import UTC, datetime

import pytest

from atlas_core import photo_index, photo_timeline
from atlas_core.pages import photos_page
from atlas_core.records import Record

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
LISBON = (38.72, -9.14)  # synthetic points: two places about 300 km apart
PORTO = (41.15, -8.61)


def photo(label, when, point=None, **extras):
    fields = {"taken": when, "kind": "photo", **extras}
    if point is not None:
        fields["latitude"], fields["longitude"] = f"{point[0]:.2f}", f"{point[1]:.2f}"
    return Record(label, "photos", when, "PRIVATE TITLE", fields)


def groups(records, **kwargs):
    return photo_timeline.timeline(records, "photos", NOW, {}, **kwargs)["places"]


@pytest.fixture
def no_network(monkeypatch):
    """Any socket connection is a test failure: the grouping and naming must never reach an outside service."""
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args)
        raise AssertionError("an outside request was attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return calls


def test_synthetic_photos_in_two_places_form_two_groups(no_network):
    records = [photo(f"a{i}", f"2026-03-0{i + 1}T10:00:00+00:00", LISBON) for i in range(3)]
    records += [photo(f"b{i}", f"2026-07-1{i}T10:00:00+00:00", PORTO) for i in range(2)]
    rows = groups(records)
    assert [row["photos"] for row in rows] == [3, 2]  # the larger group first
    assert rows[0]["label"] == "Photos from March 2026" and rows[0]["named_by"] == "dates"
    assert rows[1]["label"] == "Photos from July 2026"
    assert no_network == []


def test_a_group_with_an_indexed_place_name_uses_the_name(no_network):
    records = [
        photo("a1", "2026-03-01T10:00:00+00:00", LISBON, place="Lisbon"),
        photo("a2", "2026-03-02T10:00:00+00:00", LISBON, place="Lisbon"),
        photo("b1", "2026-07-10T10:00:00+00:00", PORTO),
    ]
    seen = []

    def namer(facts):
        seen.append(facts)
        return "1|Northern city|"

    rows = groups(records, namer=namer)
    assert rows[0] == {"label": "Lisbon", "photos": 2, "named_by": "index"}
    assert rows[1] == {"label": "Northern city", "photos": 1, "named_by": "model"}
    assert seen == [["1. 1 photos, 2026-07-10 to 2026-07-10"]]  # only the unnamed group is sent to the model
    assert no_network == []


def test_the_local_model_gets_counts_and_dates_only_and_no_outside_request_is_made(no_network):
    records = [photo("a1", "2026-03-01T10:00:00+00:00", LISBON), photo("a2", "2026-03-09T10:00:00+00:00", LISBON)]
    sent = []

    def namer(facts):
        sent.extend(facts)
        return "1|Coastal walks|"

    rows = groups(records, namer=namer)
    assert rows == [{"label": "Coastal walks", "photos": 2, "named_by": "model"}]
    text = " ".join(sent)
    assert "2 photos" in text and "2026-03-01 to 2026-03-09" in text
    assert str(LISBON[0]) not in text and f"{LISBON[1]:.2f}" not in text  # no coordinates reach the model
    assert no_network == []


def test_a_model_name_with_a_number_or_a_long_reply_is_not_used(no_network):
    records = [photo("a1", "2026-03-01T10:00:00+00:00", LISBON)]
    rows = groups(records, namer=lambda facts: "1|Trip 2 in town|\n1|one two three four five six|")
    assert rows == [{"label": "Photos from March 2026", "photos": 1, "named_by": "dates"}]


def test_an_unavailable_local_model_leaves_the_date_labels(no_network):
    def broken(facts):
        raise RuntimeError("model down")

    records = [photo("a1", "2026-03-01T10:00:00+00:00", LISBON), photo("b1", "2026-08-01T10:00:00+00:00", PORTO)]
    rows = groups(records, namer=broken)
    assert [row["label"] for row in rows] == ["Photos from March 2026", "Photos from August 2026"]


def test_photos_with_no_gps_still_appear_by_date_and_are_not_placed(no_network):
    records = [
        photo("a1", "2026-03-01T10:00:00+00:00", LISBON),
        photo("n1", "2026-03-05T10:00:00+00:00"),  # no GPS
    ]
    report = photo_timeline.timeline(records, "photos", NOW, {}, namer=None)
    assert report["places"] == [{"label": "Photos from March 2026", "photos": 1, "named_by": "dates"}]
    assert len(report["latest"]) == 2  # the photo with no GPS is still in the by-date list
    assert report["months"] == [{"month": "2026-03", "photos": 2, "videos": 0}]
    assert no_network == []


def test_the_place_groups_carry_no_coordinates():
    report = photo_timeline.timeline([photo("a1", "2026-03-01T10:00:00+00:00", LISBON)], "photos", NOW, {})
    assert "latitude" not in str(report["places"]) and "longitude" not in str(report["places"])


def test_the_index_keeps_the_rounded_place_and_the_name_it_holds_on_the_record():
    details = {"file_name": "a.jpg", "latitude": "38.7223", "longitude": "-9.1393", "place": "Lisbon"}
    rec = photo_index.snapshot_record("ph1", "photos", "photo", "2026-03-01T10:00:00+00:00", None, details)
    assert rec is not None
    assert rec.fields["latitude"] == "38.72" and rec.fields["longitude"] == "-9.14"
    assert rec.fields["place"] == "Lisbon"
    bare = photo_index.snapshot_record("ph2", "photos", "photo", "2026-03-01T10:00:00+00:00", None, {"file_name": "b.jpg"})
    assert bare is not None and "latitude" not in bare.fields and "place" not in bare.fields


# -- PAGE-02: events ---------------------------------------------------------------------------------------------------------------------------------------
def _day(day: str, count: int, **extras):
    return [photo(f"{day}-{n}", f"{day}T10:{n:02d}:00+00:00", **extras) for n in range(count)]


def test_busy_days_in_a_row_are_one_event_with_its_place_and_dates():
    records = [r for day in ("2026-01-03", "2026-02-09", "2026-03-20", "2026-04-02", "2026-05-05") for r in _day(day, 2)]
    records += _day("2026-07-10", 9, place="Porto, PT") + _day("2026-07-11", 12, place="Porto, PT") + _day("2026-07-12", 8) + _day("2026-09-01", 10)
    events = photo_timeline.timeline(records, "photos", NOW, {})["events"]
    assert events == [
        {"first": "2026-09-01", "last": "2026-09-01", "photos": 10, "place": ""},
        {"first": "2026-07-10", "last": "2026-07-12", "photos": 29, "place": "Porto, PT"},
    ]
    _, visuals = photos_page({"state": "metadata_snapshot", "months": [], "events": events})
    assert visuals[0]["title"] == "Events" and [row["label"] for row in visuals[0]["items"]] == ["1 September 2026", "Porto, PT · 10 July 2026 to 12 July 2026"]


def test_an_ordinary_day_is_no_event_for_someone_who_takes_many_photos():
    records = [r for n in range(1, 8) for r in _day(f"2026-0{n}-15", 10)] + _day("2026-08-20", 25)
    assert [event["first"] for event in photo_timeline.timeline(records, "photos", NOW, {})["events"]] == ["2026-08-20"]
