"""The chat's weather_lookup tool: the model asks, the Core runs the deterministic provider, the reading goes back, at most two rounds.
Synthetic places and readings only; no network (the fetch is a fake)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from atlas_core import chat_weather_tool as tool
from atlas_core.weather import CONFIG_FILE, GEOCODE_URL, LOCATION_CACHE, OpenMeteoProvider, WeatherReading

CITY = "Testville"
KEY = "SYNTHETIC-KEY-0002"
TOOL_LINE = '{"tool": "weather_lookup", "args": {"place": "%s"}}'
SAVED_LINE = '{"tool": "weather_lookup", "args": {}}'


class FakeProvider:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def current(self, location: str, key: str) -> WeatherReading:
        self.calls.append((location, key))
        return WeatherReading(21.5, "clear", "2026-12-27T10:00:00Z")


class Script:
    """A scripted model: returns its replies in order and records every prompt it was given."""

    def __init__(self, *replies: str) -> None:
        self.replies, self.prompts = list(replies), []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def _save_city(path, location: str = CITY) -> None:
    path.write_text(json.dumps({"location": location, "provider_key": KEY}), encoding="utf-8")


def test_saved_city_call_returns_the_reading(tmp_path):
    settings = tmp_path / CONFIG_FILE
    _save_city(settings)
    provider = FakeProvider()
    ask = Script(SAVED_LINE, "It is 21.5 degrees and clear in Testville.")
    outcome = tool.answer("How is the weather?", ask, settings, provider)
    assert outcome.rounds == 1
    assert outcome.statuses == ("ok",)
    assert outcome.text == "It is 21.5 degrees and clear in Testville."
    assert provider.calls == [(CITY, KEY)]
    assert "temperature_c=21.5" in ask.prompts[1] and "condition=clear" in ask.prompts[1] and "place=Testville" in ask.prompts[1]


def test_named_place_is_geocoded_through_the_provider(tmp_path):
    settings = tmp_path / CONFIG_FILE  # no saved city: the named place is the only location
    requested: list[str] = []

    def fetch(url: str) -> bytes:
        requested.append(url)
        if url.startswith(GEOCODE_URL):
            return json.dumps({"results": [{"latitude": 1.5, "longitude": 2.5}]}).encode()
        return json.dumps({"current": {"temperature_2m": 9.0, "weather_code": 61}}).encode()

    provider = OpenMeteoProvider(fetch, tmp_path / LOCATION_CACHE, now=lambda: datetime(2026, 12, 27, 10, tzinfo=UTC))
    ask = Script(TOOL_LINE % "Otherton", "It is 9.0 degrees with rain in Otherton.")
    outcome = tool.answer("Weather in Otherton?", ask, settings, provider)
    assert outcome.statuses == ("ok",)
    assert "name=Otherton" in requested[0]  # the place was geocoded by the provider
    assert "temperature_2m" in requested[1]
    assert "rain" in ask.prompts[1] and "place=Otherton" in ask.prompts[1]
    assert KEY not in ask.prompts[1]  # the owner's key is never sent to the model or the provider


def test_named_place_with_digits_never_reaches_the_provider(tmp_path):
    provider = FakeProvider()
    ask = Script(TOOL_LINE % "12 Example Street", "No answer.")
    outcome = tool.answer("Weather at 12 Example Street?", ask, tmp_path / CONFIG_FILE, provider)
    assert provider.calls == []
    assert outcome.statuses == ("place_not_plain",)


def test_no_city_and_no_place_returns_one_line(tmp_path):
    provider = FakeProvider()
    result = tool.lookup(tool.Call(None), tmp_path / CONFIG_FILE, provider)
    line = tool.result_line(result)
    assert line == "weather_lookup: not_configured"
    assert "\n" not in line
    assert provider.calls == []


def test_loop_stops_after_two_rounds(tmp_path):
    settings = tmp_path / CONFIG_FILE
    _save_city(settings)
    provider = FakeProvider()
    ask = Script(SAVED_LINE, SAVED_LINE, SAVED_LINE, "never reached")
    outcome = tool.answer("Weather?", ask, settings, provider)
    assert len(provider.calls) == 2  # the provider ran exactly twice
    assert len(ask.prompts) == 3  # the model was asked once, then after each of the two results
    assert outcome.rounds == 2
    assert outcome.text == tool.REFUSED_TEXT  # still asking after the last round: never shown


def test_numbers_not_returned_by_the_tool_are_refused(tmp_path):
    settings = tmp_path / CONFIG_FILE
    _save_city(settings)
    ask = Script(SAVED_LINE, "It will be 35.0 degrees.")
    outcome = tool.answer("Weather?", ask, settings, FakeProvider())
    assert outcome.text == tool.REFUSED_TEXT


def test_plain_question_makes_no_call(tmp_path):
    provider = FakeProvider()
    ask = Script("Two plus two is 4.")
    outcome = tool.answer("What is two plus two?", ask, tmp_path / CONFIG_FILE, provider)
    assert outcome.rounds == 0
    assert outcome.text == "Two plus two is 4."
    assert provider.calls == []
    assert len(ask.prompts) == 1


def test_parse_is_strict():
    assert tool.parse(SAVED_LINE) == tool.Call(None)
    assert tool.parse(TOOL_LINE % "Otherton") == tool.Call("Otherton")
    assert tool.parse('{"tool": "web_lookup", "args": {}}') is None
    assert tool.parse('{"tool": "weather_lookup", "args": {"place": "x", "extra": 1}}') is None
    assert tool.parse('{"tool": "weather_lookup", "args": {"place": 7}}') is None
    assert tool.parse("Sunny in Testville.") is None
    assert tool.looks_like_call('{"tool": "weather_lookup", "args": {"place": 7}}')
