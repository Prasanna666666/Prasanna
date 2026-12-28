"""Today at a glance: weather, schedule, what is due and what is coming up, all from code (day_glance.py). Synthetic data only."""

import json
from datetime import UTC, date

import pytest

from atlas_core import day_glance, pages, weather

TODAY = date(2026, 12, 28)
RECORDS = [
    ("calendar", "Tomorrow early", {"starts": "2026-12-29T08:00:00+00:00"}),
    ("calendar", "Team planning", {"starts": "2026-12-28T10:30:00+00:00"}),
    ("calendar", "Next week", {"starts": "2027-01-05T10:30:00+00:00"}),
    ("calendar", "No usable time", {"starts": "soon"}),
    ("travel", "Cancelled trip", {"starts": "2026-12-28T09:00:00+00:00", "journey_status": "not_taken"}),
    ("admin", "Parking permit", {"status": "open", "due_on": "2026-12-27"}),
    ("admin", "Settled letter", {"status": "resolved", "due_on": "2026-12-28"}),
    ("admin", "Home insurance", {"status": "open", "renewal_on": "2027-01-14"}),
    ("inventory", "Winter boots", {"return_by": "2027-01-01"}),
    ("inventory", "Sold bike", {"return_by": "2027-01-01", "ownership_status": "sold"}),
    ("commitments", "Send photos", {"status": "open", "due_on": "2026-12-28", "person": "Sam"}),
]


def test_the_schedule_is_today_and_tomorrow_in_time_order_with_todays_meals():
    meals = {"2026-12-28:dinner": {"recipe": "Lentil pasta", "eaten": False}, "2026-12-28:lunch": {"recipe": "Soup", "eaten": True}}
    assert day_glance.schedule(RECORDS, meals, TODAY, UTC) == [
        {"label": "Team planning", "value": "Today 10:30"},
        {"label": "Tomorrow early", "value": "Tomorrow 08:00"},
        {"label": "Lentil pasta", "value": "Dinner"},
    ]


def test_what_is_due_is_open_soonest_first_and_a_bill_keeps_its_exact_amount():
    bills = [
        {"description": "Electricity", "due_date": "2026-12-29", "currency": "EUR", "amount": "86.40"},
        {"description": "Later", "due_date": "2027-02-01", "currency": "EUR", "amount": "1.00"},
    ]
    assert day_glance.due(RECORDS, bills, TODAY) == [
        {"label": "Parking permit", "value": "1 day late"},
        {"label": "Send photos", "value": "Today"},
        {"label": "Electricity", "value": "EUR 86.40 · Tomorrow"},
        {"label": "Winter boots", "value": "Return in 4 days"},
    ]


def test_coming_up_holds_birthdays_and_renewals():
    rows = day_glance.soon(RECORDS, [{"person": "Maya", "kind": "birthday", "days_left": 3}, {"person": "Far", "kind": "birthday", "days_left": 90}], TODAY)
    assert rows == [{"label": "Maya · birthday", "value": "In 3 days"}, {"label": "Home insurance", "value": "Renews in 17 days"}]


def _provider(tmp_path, asked, **daily):
    body = {
        "current": {"temperature_2m": 6.8, "weather_code": 61},
        "daily": {
            "time": ["2026-12-28", "2026-12-29"],
            "weather_code": [61, 1],
            "temperature_2m_min": [3.2, 2.0],
            "temperature_2m_max": [8.1, 7.0],
            "precipitation_probability_max": [70, None],
        }
        | daily,
    }

    def fetch(url):
        asked.append(url)
        return json.dumps({"results": [{"latitude": 52.38, "longitude": 4.64}]} if "geocoding" in url else body).encode()

    (tmp_path / weather.CONFIG_FILE).write_text(json.dumps({"location": "Haarlem", "provider_key": "synthetic"}))
    return weather.WeatherService(tmp_path / weather.CONFIG_FILE, weather.OpenMeteoProvider(fetch, tmp_path / weather.LOCATION_CACHE))


def test_the_weather_is_the_providers_reading_and_is_asked_for_once_in_a_quarter_of_an_hour(tmp_path):
    asked: list[str] = []
    service = _provider(tmp_path, asked)
    first = service.day()
    assert service.day() == first and sum("forecast" in url for url in asked) == 1
    assert day_glance.weather_rows(first) == (
        "7° rain",
        [{"label": "Now", "value": "7° rain"}, {"label": "2026-12-28", "value": "3° to 8°, rain 70%"}, {"label": "2026-12-29", "value": "2° to 7°, clear"}],
    )
    assert not any("synthetic" in url for url in asked)  # the saved key is never sent


@pytest.mark.parametrize("bad", [{"temperature_2m_max": [900.0, 7.0]}, {"precipitation_probability_max": [170, None]}])
def test_an_impossible_forecast_day_is_dropped(tmp_path, bad):
    assert [day["day"] for day in _provider(tmp_path, [], **bad).day()["days"]] == ["2026-12-29"]


def test_no_place_or_no_answer_shows_no_weather(tmp_path):
    assert day_glance.visuals({"weather": weather.WeatherService(tmp_path / "none.json", None).day()}) == []
    service = _provider(tmp_path, [], time=[])
    assert service.day() == {"status": "provider_error"} and day_glance.visuals({"weather": service.day()}) == []


def test_today_carries_the_day_before_any_money_or_health_source_is_on():
    body = pages.build("today", {"day": {"weather": {}, "schedule": [{"label": "Team planning", "value": "Today 10:30"}], "due": [], "soon": []}}, [])
    assert [visual["title"] for visual in body["visuals"]] == ["Your day"] and body["status"] == "ok"


def _forecast(**day):
    return {
        "status": "ok",
        "temperature_c": 12.0,
        "condition": "cloudy",
        "days": [{"day": "2026-12-28", "low_c": 10.0, "high_c": 14.0, "rain_percent": 5, "condition": "cloudy"} | day],
    }


@pytest.mark.parametrize(
    ("day", "wanted"),
    [
        ({"feels_low_c": -8.0, "condition": "snow"}, ["Heavy winter coat", "Hat", "Gloves", "Scarf", "Boots with grip"]),
        ({"feels_low_c": 1.0, "rain_percent": 70}, ["Winter coat", "Hat", "Gloves", "Scarf", "Umbrella", "Waterproof shoes"]),
        ({"feels_low_c": 10.0, "rain_percent": 70, "wind_kmh": 50.0}, ["Light jacket", "Rain jacket", "Waterproof shoes"]),
        ({"feels_low_c": 11.0, "high_c": 24.0, "uv_index": 6.0}, ["Light jacket", "Sunglasses and sunscreen", "Layers you can take off"]),
        ({"feels_low_c": 22.0, "high_c": 29.0}, ["Light jacket", "Layers you can take off"]),  # it is 12 degrees now, colder than the forecast low
    ],
)
def test_what_to_wear_follows_how_cold_it_feels_rain_snow_wind_and_sun(day, wanted):
    assert [row["label"] for row in day_glance.wear(_forecast(**day))] == wanted


def test_nothing_is_suggested_without_todays_forecast():
    assert day_glance.wear({"status": "ok", "temperature_c": 3.0, "condition": "clear"}) == [] and day_glance.wear({"status": "provider_error"}) == []


def test_the_weather_request_gives_only_an_approximate_area_and_never_an_address(tmp_path):
    asked: list[str] = []
    service = _provider(tmp_path, asked)
    service.day()
    assert "latitude=52.4&longitude=4.6&" in asked[-1]  # the stored 52.38 and 4.64 are never sent
    assert all("records" not in url and len(url) < 400 for url in asked)
    asked.clear()
    (tmp_path / weather.CONFIG_FILE).write_text(json.dumps({"location": "Example Street 12, Haarlem", "provider_key": "synthetic"}))
    assert service.day() == {"status": "provider_error"} and asked == []  # nothing left the machine
