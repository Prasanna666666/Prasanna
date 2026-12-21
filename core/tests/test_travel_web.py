"""SCR-01 (Travel screen): the form becomes a valid TripCompareRequest, and the page shows only what the Core returns (escaped). Synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_travel_web import compare, request_from_form, travel_page

FORM = {
    "currency": "eur",
    "budget_minor": "100000",
    "id1": "rail",
    "route_minor1": "4000",
    "stay_minor1": "",
    "other_minor1": "1000",
    "id2": "coach",
    "route_minor2": "2500",
    "stay_minor2": "",
    "other_minor2": "",
}


def test_a_valid_form_becomes_the_core_request_with_currency_in_upper_case():
    request = request_from_form(FORM)
    assert request["currency"] == "EUR" and request["budget_minor"] == 100000 and len(request["options"]) == 2
    assert request["options"][0]["route_minor"] == 4000 and request["options"][1]["stay_minor"] is None


def test_fewer_than_two_options_or_a_bad_amount_is_refused():
    assert request_from_form({**FORM, "id2": ""}) is None
    assert request_from_form({**FORM, "route_minor1": "12.5"}) is None
    assert request_from_form({**FORM, "currency": "EURO"}) is None


def test_the_page_shows_the_core_totals_and_escapes_option_names():
    reply = {
        "status": "supplied_quotes_only",
        "lowest_cost_ids": ["coach"],
        "options": [
            {"id": "<b>x</b>", "total_minor": 3500, "remaining_budget_minor": 96500, "missing": []},
        ],
    }
    page = travel_page(FORM, reply, connected=True).decode()
    assert "Lowest cost: coach" in page and "3500" in page and "&lt;b&gt;x&lt;/b&gt;" in page


def test_without_a_core_the_page_says_so_and_nothing_is_sent():
    sent = []
    _, reply = compare(None, FORM)
    assert reply is None and "Travel comparison needs the Core" in travel_page(FORM, None, connected=False).decode()
    _, reply = compare(lambda path, body: sent.append(path) or {"status": "other"}, FORM)
    assert reply is None and sent == ["/v1/travel/compare"]  # the request is sent; a reply that is not supplied_quotes_only is refused


def test_a_superscript_digit_in_an_amount_is_refused_not_raised():
    # Audit finding 24 (21 Dec): str.isdigit() accepts "²", and int("²") raised ValueError inside the website's POST handler.
    form = dict(FORM, route_minor1="²")
    assert request_from_form(form) is None
    assert compare(lambda path, body: {"status": "supplied_quotes_only", "options": []}, form) == (form, None)
