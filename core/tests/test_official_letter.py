"""UC-025: explain an official letter from its exact lines, track its deadline and renewals, prepare a form draft.
SYNTHETIC letters and records only."""

from __future__ import annotations

import pytest

from atlas_core.errors import CoreError
from atlas_core.official_letter import admin_proposal, form_draft, next_renewal, read_letter

LETTER = """Synthetic Council Tax Office
Our ref: CT-2026-00417
Dear resident,
Your annual bill for 2027 is £1,482.50.
You must pay the first instalment of £148.25 by 15 January 2027.
Please tell us about any change of address before 2027-03-31.
This letter was printed on 03/04/2026.
Failure to pay may lead to a reminder notice.
"""


def test_references_dates_and_amounts_are_found_with_their_exact_lines():
    reading = read_letter(LETTER)
    assert reading.references == [{"reference": "CT-2026-00417", "line": "Our ref: CT-2026-00417"}]
    assert [(a["currency"], a["minor"]) for a in reading.amounts] == [("GBP", 148_250), ("GBP", 14_825)]
    assert reading.amounts[1]["line"] == "You must pay the first instalment of £148.25 by 15 January 2027."
    assert [d["date"] for d in reading.dates] == ["2027-01-15", "2027-03-31", None]


def test_the_deadline_is_the_earliest_unambiguous_date_on_a_line_that_sets_one():
    reading = read_letter(LETTER)
    assert reading.deadline is not None and reading.deadline["date"] == "2027-01-15"
    assert reading.deadline["line"] == "You must pay the first instalment of £148.25 by 15 January 2027."


def test_a_date_that_reads_two_ways_is_ambiguous_and_never_a_deadline():
    reading = read_letter("Please reply by 03/04/2027.")
    assert reading.deadline is None
    assert reading.dates[0]["ambiguous"] is True and reading.dates[0]["could_be"] == ["2027-03-04", "2027-04-03"]
    assert read_letter("Please reply by 25/04/2027.").deadline["date"] == "2027-04-25"  # only one reading is a date


def test_impossible_dates_are_not_read_as_dates():
    assert read_letter("Pay by 31 February 2027 or 2027-13-01.").dates == []


def test_requests_are_listed_as_the_exact_lines():
    asks = read_letter(LETTER).asks
    assert asks == [
        "You must pay the first instalment of £148.25 by 15 January 2027.",
        "Please tell us about any change of address before 2027-03-31.",
        "Failure to pay may lead to a reminder notice.",
    ]


def test_the_admin_record_is_proposed_for_the_owner_to_confirm():
    proposal = admin_proposal(read_letter(LETTER), "Synthetic Council Tax Office")
    assert proposal["confirm"] is True
    fields = proposal["fields"]
    assert fields["issuer"] == "Synthetic Council Tax Office" and fields["reference"] == "CT-2026-00417"
    assert fields["due_on"] == "2027-01-15" and fields["status"] == "open"
    assert proposal["ambiguous_dates"] == ["03/04/2026"]


def test_other_currencies_and_formats_are_read():
    amounts = read_letter("A fee of EUR 75.00 and $1,200 is due.").amounts
    assert [(a["currency"], a["minor"]) for a in amounts] == [("EUR", 7_500), ("USD", 120_000)]


@pytest.mark.parametrize("text", ["", "   \n", "x" * 50_001])
def test_an_empty_or_huge_letter_is_refused(text):
    with pytest.raises(CoreError):
        read_letter(text)


def test_the_next_renewal_is_on_or_after_today_and_counts_missed_cycles():
    assert next_renewal("2026-02-10", 12, "2026-12-21") == {"due_on": "2027-02-10", "days_left": 51, "clamped": False, "missed": 0}
    late = next_renewal("2024-06-01", 12, "2026-12-21")
    assert late["due_on"] == "2027-06-01" and late["missed"] == 2
    assert next_renewal("2026-12-21", 1, "2027-01-21")["days_left"] == 0
    assert next_renewal("2026-01-31", 1, "2026-02-01") == {"due_on": "2026-02-28", "days_left": 27, "clamped": True, "missed": 0}


@pytest.mark.parametrize(
    ("last", "every", "today"),
    [("2027-01-01", 12, "2026-12-21"), ("2026-01-01", 0, "2026-12-21"), ("2026-01-01", True, "2026-12-21"), ("bad", 12, "2026-12-21")],
)
def test_bad_renewals_are_refused(last, every, today):
    with pytest.raises(CoreError):
        next_renewal(last, every, today)


def test_a_form_draft_fills_from_records_names_the_source_and_lists_what_is_missing():
    records = [
        {"record_id": "contact-me", "fields": {"full_name": "Alex Example", "address": "1 Synthetic Road"}},
        {"record_id": "admin-ct", "fields": {"reference": "CT-2026-00417", "address": "old address"}},
    ]
    draft = form_draft(["full_name", "address", "reference", "national_insurance"], records)
    assert draft["draft"] is True and draft["submitted"] is False
    assert draft["filled"]["address"] == {"value": "1 Synthetic Road", "from": "contact-me"}
    assert draft["filled"]["reference"]["from"] == "admin-ct"
    assert draft["missing"] == ["national_insurance"]


@pytest.mark.parametrize("required", [[], ["a", "a"]])
def test_a_form_needs_each_field_named_once(required):
    with pytest.raises(CoreError):
        form_draft(required, [])
