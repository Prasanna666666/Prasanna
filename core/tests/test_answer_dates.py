"""CHAT-01: an answer that writes a stored date in words keeps its source, and a wrong date does not. Synthetic data."""

import pytest

from atlas_core.answer import _faithful, _one_date, with_missing_citations
from atlas_core.evidence import StoredSource

TRIPS = {"Kyoto": ("2027-05-02", "2027-05-14"), "Lisbon": ("2027-01-21", "2027-01-25")}
STORED = {
    place: StoredSource(
        place,
        "calendar",
        f"Trip\nrecord: {place} holiday\ndestination: {place}\nstarts: {starts}T08:00:00+00:00\nends: {ends}T20:00:00+00:00\njourney_status: planned",
    )
    for place, (starts, ends) in TRIPS.items()
}
PASSAGES = [
    {"text": trip.text, "evidence": {"source_id": place, "source_type": "calendar", "version_sha256": trip.version_sha256}} for place, trip in STORED.items()
]


def _stands(draft):
    cited = with_missing_citations(draft, (), PASSAGES)
    return {c["evidence"]["source_id"] for c in cited}, bool(cited) and _faithful(draft, [c["quote"] for c in cited], cited, STORED)


@pytest.mark.parametrize(
    ("draft", "places"),
    [
        ("You go to Kyoto, which begins on May 2nd, 2027, and lasts until May 14th, 2027.", {"Kyoto"}),
        ("You’ve booked a trip to Kyoto, starting on May 2nd, 2027, and concluding on May 14th, 2027.", {"Kyoto"}),
        ("You have a trip planned to Kyoto, scheduled from May 2nd to May 14th, 2027.", {"Kyoto"}),
        ("Your Lisbon holiday runs from 21 January 2027 to 25 January 2027.", {"Lisbon"}),
        ("You travel to Lisbon, Portugal, from January 21st to January 25th, 2027.", {"Lisbon"}),
    ],
)
def test_a_date_in_words_is_proven_by_the_stored_date(draft, places):
    assert _stands(draft) == (places, True)


@pytest.mark.parametrize(
    "draft",
    [
        "You go to Kyoto, which begins on June 2nd, 2027.",  # another month
        "You go to Kyoto, which begins on May 3rd, 2027.",  # another day
        "You go to Kyoto on January 21st, 2027.",  # another trip's date
        "You go to Kyoto on May 2nd, 2027, for 19 days.",
    ],
)
def test_a_wrong_date_or_length_is_not(draft):
    assert not _stands(draft)[1]


def test_dates_are_read_in_one_form():
    assert _one_date("on May 2nd, 2027, 14 January 2027 and 3 Feb") == "on 2027-05-02, 2027-01-14 and 02-03"
    assert _one_date("you may 2 times; march 4 miles") == "you may 2 times; march 4 miles"


def test_a_status_in_any_saved_record_is_a_fact_whichever_word_it_is():
    from atlas_core.answer import _settled

    record = "Purchase\nrecord: Garden bench\nstatus: expected\namount: 120"
    assert _settled([record])("The bench is expected.") == "The bench is ."
    assert _settled(["The bench is expected."])("The bench is expected.") == "The bench is expected."  # plain text may still be a doubt
