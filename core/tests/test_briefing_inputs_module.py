"""Scoped briefing inputs (atlas_core.briefing_inputs): connected weather is checked, never guessed."""

from datetime import UTC, datetime, timedelta

from atlas_core.briefing_inputs import connected_weather

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def reading(**over):
    item = {"area": "Leeds", "temperature_tenths_c": -25, "condition": "clear", "observed_at": (NOW - timedelta(minutes=30)).isoformat()}
    item.update(over)
    return item


def test_a_fresh_reading_is_shown_with_its_provider_label_and_a_signed_one_decimal_temperature():
    view = connected_weather(reading(), NOW)
    assert "Leeds" in str(view)
    assert "-2.5 °C" in str(view)
    assert "provider reading" in str(view)


def test_a_reading_that_is_not_a_dict_is_unavailable():
    assert "unconfirmed" in str(connected_weather("sunny", NOW))


def test_a_stale_reading_older_than_three_hours_is_unavailable():
    old = (NOW - timedelta(hours=4)).isoformat()
    assert "unconfirmed" in str(connected_weather(reading(observed_at=old), NOW))


def test_an_out_of_range_temperature_is_unavailable():
    assert "unconfirmed" in str(connected_weather(reading(temperature_tenths_c=99999), NOW))
