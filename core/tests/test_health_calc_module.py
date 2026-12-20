"""Exact Health summary helpers (atlas_core.health_calc): instants compared in UTC, never invented."""

from atlas_core.health_calc import utc_recorded_date


def test_a_calendar_day_is_kept_as_recorded_without_inventing_a_time():
    assert utc_recorded_date("2026-12-20") == "2026-12-20"


def test_an_instant_with_an_offset_is_converted_to_utc():
    assert utc_recorded_date("2026-12-20T13:00:00+01:00") == "2026-12-20T12:00:00.000000+00:00"


def test_an_unparseable_value_falls_back_to_its_date_part():
    assert utc_recorded_date("2026-12-20xx") == "2026-12-20"
