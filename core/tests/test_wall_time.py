"""The scheduler must not silently shift a local commitment or choose the first fold."""

from datetime import UTC

import pytest

from atlas_core.wall_time import WallTimeError, resolve_wall_time


def test_normal_named_zone_yields_a_single_explicit_offset():
    found = resolve_wall_time("2024-12-01T10:15", "Asia/Kolkata")
    assert found.state == "exact" and found.time_zone == "Asia/Kolkata"
    assert [choice.isoformat() for choice in found.choices] == ["2024-12-01T10:15:00+05:30"]
    assert found.choices[0].astimezone(UTC).isoformat() == "2024-12-01T04:45:00+00:00"


def test_repeated_autumn_minute_returns_both_occurrences_in_utc_order():
    found = resolve_wall_time("2024-10-27T02:30", "Europe/Amsterdam")
    assert found.state == "ambiguous" and found.local_minute == "2024-10-27T02:30"
    assert [choice.isoformat() for choice in found.choices] == ["2024-10-27T02:30:00+02:00", "2024-10-27T02:30:00+01:00"]


@pytest.mark.parametrize(
    ("local", "zone"),
    [
        ("2024-03-31T02:30", "Europe/Amsterdam"),
        ("2024-10-06T02:15", "Australia/Lord_Howe"),  # a half-hour rather than hour-long gap
        ("2011-12-30T12:00", "Pacific/Apia"),  # an entire skipped local date
    ],
)
def test_nonexistent_wall_times_are_not_shifted(local, zone):
    found = resolve_wall_time(local, zone)
    assert found.state == "nonexistent" and found.choices == ()


@pytest.mark.parametrize(
    ("local", "zone", "reason"),
    [
        ("2024-01-01T12:00", "Europe/Unknown", "unavailable_time_zone"),
        ("2024-01-01T12:00", "CET", "invalid_wall_time"),
        ("2024-01-01T12:00+01:00", "Europe/Amsterdam", "invalid_wall_time"),
        ("2024-02-31T12:30", "Europe/Amsterdam", "invalid_wall_time"),
        ("1000-02-04T12:30", "Europe/Amsterdam", "unsupported_year"),
    ],
)
def test_invalid_or_unavailable_values_do_not_fall_back_to_system_zone(local, zone, reason):
    with pytest.raises(WallTimeError, match=f"^{reason}$"):
        resolve_wall_time(local, zone)


def test_signed_calendar_preview_returns_both_folds_and_never_creates_a_commitment(tmp_path):
    from conftest import World
    from test_api import Harness

    world = World(tmp_path, [])
    owner = Harness(world)
    path = "/v1/calendar/resolve-local-time"
    body = {"local_minute": "2024-10-27T02:30", "time_zone": "Europe/Amsterdam"}
    status, payload = owner.json("POST", path, body, version="1.1")
    assert status == 200 and payload["state"] == "ambiguous"
    assert payload["time_zone"] == "Europe/Amsterdam" and payload["local_minute"] == body["local_minute"]
    assert payload["choices"] == [
        {"utc": "2024-10-27T00:30:00+00:00", "offset_seconds": 7200},
        {"utc": "2024-10-27T01:30:00+00:00", "offset_seconds": 3600},
    ]
    status, gap = owner.json("POST", path, {**body, "local_minute": "2024-03-31T02:30"}, version="1.1")
    assert status == 200 and gap["state"] == "nonexistent" and gap["choices"] == []
    assert Harness(world, owner=False).json("POST", path, body, version="1.1")[0] == 403
    assert owner.json("POST", path, body, version="1.1", sign=False)[0] == 401
    assert owner.json("POST", path, body, version="1.0")[0] == 404
    assert world.store.conversations() == []


def test_calendar_conflicts_compare_fold_instants_even_with_the_same_zone_object():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from atlas_core.watchers import calendar_conflicts

    amsterdam = ZoneInfo("Europe/Amsterdam")
    start = datetime(2024, 10, 27, 2, 30, tzinfo=amsterdam, fold=0)
    end = datetime(2024, 10, 27, 2, 30, tzinfo=amsterdam, fold=1)
    inner_start = datetime(2024, 10, 27, 2, 5, tzinfo=amsterdam, fold=1)
    inner_end = datetime(2024, 10, 27, 2, 20, tzinfo=amsterdam, fold=1)
    assert [n.dedupe_key for n in calendar_conflicts([("long", start, end), ("inside", inner_start, inner_end), ("instant", inner_start, inner_start)])] == [
        "conflict:inside:long"
    ]
