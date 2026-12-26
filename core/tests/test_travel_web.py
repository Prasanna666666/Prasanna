"""SCR-01 (Travel screen): the form becomes a valid TripCompareRequest, and the page shows only what the Core returns (escaped). Synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_travel_web import _change, compare, request_from_form, travel_page, trips_section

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
    assert reply is None and "Travel comparison is not available" in travel_page(FORM, None, connected=False).decode()
    _, reply = compare(lambda path, body: sent.append(path) or {"status": "other"}, FORM)
    assert reply is None and sent == ["/v1/travel/compare"]  # the request is sent; a reply that is not supplied_quotes_only is refused


def test_a_superscript_digit_in_an_amount_is_refused_not_raised():
    # Audit finding 24 (21 Dec): str.isdigit() accepts "²", and int("²") raised ValueError inside the website's POST handler.
    form = dict(FORM, route_minor1="²")
    assert request_from_form(form) is None
    assert compare(lambda path, body: {"status": "supplied_quotes_only", "options": []}, form) == (form, None)


def test_an_ordinary_completed_form_with_blank_checks_is_a_contract_valid_request():
    """Review finding 2 (SCR-05, TRV-01): blank Entry, Diet and Access are 'not_checked', never the 'none' the Core refuses."""
    from atlas_core.contracts import validate

    request = request_from_form(FORM)
    assert request is not None
    assert [(o["entry"], o["diet"], o["access"]) for o in request["options"]] == [("not_checked",) * 3] * 2
    validate("TripCompareRequest", request, version="1.1")


def test_a_check_value_outside_the_contract_is_refused_before_the_core_is_asked():
    assert request_from_form({**FORM, "entry1": "none"}) is None
    assert request_from_form({**FORM, "diet2": "maybe"}) is None


def test_the_form_offers_the_core_check_values_as_labeled_selects():
    page = travel_page({}, None, connected=True).decode()
    for name in ("entry1", "diet2", "access2"):
        assert f"<select name='{name}'>" in page
    assert page.count("<option value='not_checked' selected>") == 9


def test_comparison_totals_are_exact_decimals_only_for_a_known_two_decimal_currency():
    reply = {
        "status": "supplied_quotes_only",
        "currency": "EUR",
        "lowest_cost_ids": [],
        "options": [{"id": "a", "total_minor": 1005, "remaining_budget_minor": -5, "missing": []}],
    }
    page = travel_page(FORM, reply, connected=True).decode()
    assert "<td>10.05 EUR</td><td>-0.05 EUR</td>" in page
    assert "<td>1005 minor units</td>" in travel_page(FORM, {**reply, "currency": "JPY"}, connected=True).decode()


def test_ticks_are_offered_only_for_unchecked_items_of_a_saved_trip_with_a_version():
    fields = {"starts": "2027-03-01T09:00:00+01:00", "route_checked": "yes", "packing_checklist": "0\tDocuments\tpass\n1\tcoat\n0\tshoes"}
    listing = {"records": [{"id": "trip-x", "version": 4, "title": "Synthetic", "fields": fields}]}
    page = trips_section(listing, None, "trip-x")
    assert "name='item' value='check:stay_checked'" in page and "name='item' value='check:route_checked'" not in page
    assert "name='item' value='pack:0'" in page and "name='item' value='pack:2'" in page and "name='item' value='pack:1'" not in page
    assert "name='version' value='4'" in page
    no_version = trips_section({"records": [{"id": "trip-x", "title": "Synthetic", "fields": fields}]}, None, "trip-x")
    assert "name='item'" not in no_version  # without a version the page offers no tick at all


def test_a_tick_changes_only_its_own_item_and_an_unknown_or_checked_item_changes_nothing():
    fields = {"route_checked": "yes", "packing_checklist": "0\tDocuments\tpass\n1\tcoat"}
    assert _change(fields, "check:route_checked") is None  # already ticked
    assert _change(fields, "check:journey_status") is None  # not a checklist item
    assert _change(fields, "check:stay_checked") == ({"stay_checked": "yes"}, "Stay")
    assert _change(fields, "pack:0") == ({"packing_checklist": "1\tDocuments\tpass\n1\tcoat"}, "pass")
    assert _change(fields, "pack:1") is None and _change(fields, "pack:7") is None and _change(fields, "pack:x") is None
    assert _change(fields, "pack:0 ") is None and _change(fields, "delete:route_checked") is None


def test_a_calendar_list_cut_at_its_page_limit_says_more_exist_and_a_short_one_says_nothing():
    fields = {"starts": "2027-03-01T09:00:00+01:00", "ends": "2027-03-01T18:00:00+01:00"}
    listing = {"records": [{"id": "trip-x", "version": 1, "title": "Synthetic", "fields": fields}]}
    event = {"title": "Synthetic meeting", "fields": {"starts": "2027-03-01T10:00:00+01:00"}}
    capped = trips_section(listing, {"records": [event], "next_cursor": "50:7"}, "trip-x")
    assert "Showing the first calendar events only; more events exist" in capped
    assert "Synthetic meeting" in capped
    under = trips_section(listing, {"records": [event], "next_cursor": None}, "trip-x")
    assert "more events exist" not in under and "Synthetic meeting" in under
    assert "more events exist" not in trips_section(listing, None, "trip-x")  # no calendar read at all: the missing notice is shown instead
