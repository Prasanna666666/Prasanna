"""The chat asks the connected home live and answers from exact sums; nothing is stored (UC-052, CHAT-01). A made-up home only."""

from __future__ import annotations

from atlas_core.app import _Retriever, _Sources
from atlas_core.errors import CoreError
from atlas_core.evidence import sha256_text
from atlas_core.live_home import MAX_PAGES, LiveHome, page

DAYS = [{"day": "2026-12-24", "energy_wh": 12_800}, {"day": "2026-12-25", "energy_wh": 9_400}, {"day": "2026-12-26", "energy_wh": 8_900}]
SUMMARY = {
    "starts_at": "2026-12-24T00:00:00+00:00",
    "ends_at": "2026-12-27T00:00:00+00:00",
    "measured_wh": 31_100,
    "estimated_wh": 1_500,
    "missing_seconds": 0,
    "measured_days": DAYS,
    "devices": [{"id": "heat-pump", "measured_wh": 14_250}, {"id": "oven", "measured_wh": 2_000}],
    "comfort": [{"observed_at": "2026-12-26T21:00:00+00:00", "temperature_tenths_c": 205, "humidity_tenths_percent": 430, "quality": "measured"}],
}


class Home:
    def __init__(self) -> None:
        self.asked, self.reply, self.allowed = 0, {"status": "available", "summary": SUMMARY}, True

    def __call__(self):
        self.asked += 1
        if self.reply is None:
            raise CoreError("unavailable")
        return self.reply

    def permitted(self, _source):
        return self.allowed


def _live():
    home = Home()
    return home, LiveHome(home, home)


def test_the_page_states_exact_sums_and_keeps_estimates_apart():
    said = page({"status": "available", "summary": SUMMARY})
    assert "the home used 31.1 kWh measured" in said and "1.5 kWh is an estimate" in said
    assert "on average 10.4 kWh a day" in said and "The most was 12.8 kWh on Thursday 24 December 2026" in said
    assert "heat-pump 14.2 kWh" in said and "20.5 °C with 43 % humidity" in said
    assert page({"status": "not_connected", "summary": None}) is None


def test_a_question_about_energy_asks_the_home_and_any_other_does_not():
    home, live = _live()
    retriever, sources = _Retriever({}, live=live), _Sources({}, live)
    assert live.search("notes", "passport number") == [] and live.search("finance", "electricity") == [] and home.asked == 0
    hit = live.search("notes", "how much electricity did we use yesterday")[0]
    stored = sources.get(hit["evidence"]["source_id"])
    assert "Friday 25 December 2026 9.4 kWh" in hit["text"] and stored.text == hit["text"]
    assert stored.version_sha256 == hit["evidence"]["version_sha256"] == sha256_text(hit["text"])
    assert retriever.search("notes", "electricity") == []  # no such index configured in this Core


def test_a_home_that_does_not_answer_or_is_not_allowed_gives_nothing():
    home, live = _live()
    hit = live.search("notes", "energy")[0]
    home.allowed = False
    assert live.search("notes", "energy") == [] and live.get(hit["evidence"]["source_id"]) is None
    home.allowed, home.reply = True, None
    assert live.search("notes", "energy") == []


def test_only_the_latest_pages_are_held():
    home, live = _live()
    for wh in range(MAX_PAGES + 3):
        home.reply = {"status": "available", "summary": {**SUMMARY, "measured_wh": 1_000 * wh}}
        live.search("notes", "energy")
    assert len(live._pages) == MAX_PAGES
