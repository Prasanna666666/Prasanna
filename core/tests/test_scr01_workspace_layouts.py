"""SCR-01: a daily page is not a form wall. Travel asks in plain words and the currency, keeps the comparison folded until wanted and draws the
result as bars; Photos shows the pictures before its bulk tools. Synthetic data only."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from atlas_travel_web import request_from_form, travel_page  # noqa: E402

EUROS = {"currency": "eur", "budget": "1000", "id1": "rail", "route1": "40.50", "id2": "coach", "route2": "25", "other2": "0.05"}


def _visible_words(page: str) -> str:
    body = page.split("</style>", 1)[1]
    return re.sub(r"<script>.*?</script>|<[^>]+>", " ", body, flags=re.S)


def test_the_travel_page_asks_in_plain_words_and_keeps_the_comparison_folded():
    page = travel_page({}, None, connected=True).decode()
    words = _visible_words(page)
    for internal in ("route_minor", "stay_minor", "other_minor", "minor units"):
        assert internal not in words
    assert "Getting there (EUR)" in words and "Budget (EUR)" in words
    assert "<details class='compare'><summary>Compare options by cost</summary>" in page


def test_amounts_typed_in_the_currency_become_exact_minor_units():
    request = request_from_form(EUROS)
    assert request["budget_minor"] == 100_000
    assert [(o["route_minor"], o["stay_minor"], o["other_minor"]) for o in request["options"]] == [(4050, None, None), (2500, None, 5)]


@pytest.mark.parametrize("change", [{"route1": "40.505"}, {"route1": "-1"}, {"route1": "1e3"}, {"route1": "²"}, {"budget": "10000000"}, {"currency": "JPY"}])
def test_an_amount_that_is_not_exact_in_the_currency_is_refused(change):
    assert request_from_form({**EUROS, **change}) is None


def test_the_result_is_drawn_as_bars_with_the_same_figures_in_words():
    reply = {
        "status": "supplied_quotes_only",
        "currency": "EUR",
        "lowest_cost_ids": ["coach"],
        "options": [
            {"id": "rail", "total_minor": 4050, "remaining_budget_minor": 95950, "missing": []},
            {"id": "coach", "total_minor": 2505, "remaining_budget_minor": 97495, "missing": []},
        ],
    }
    page = travel_page(EUROS, reply, connected=True).decode()
    assert page.count("<meter min='0' max='4050'") == 2
    assert "aria-label='Total for coach: 25.05 EUR'" in page and "<strong>25.05 EUR</strong>" in page
    assert "value='40.50'" in page  # what the owner typed stays in the form


def test_the_pictures_come_before_the_photo_tools():
    source = (TOOLS / "atlas_photos.py").read_text(encoding="utf-8")
    assert "{wall}<details class='quiet-tools' open><summary>With the ticked photos</summary>" in source
