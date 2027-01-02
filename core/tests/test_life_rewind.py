"""UC-057: two date selections, current revisions, verified links and exact original evidence, synthetic only."""

from datetime import date

import pytest

from atlas_core.life_rewind import (
    DOMAINS,
    EvidenceRef,
    Interval,
    Observation,
    OriginalEvidence,
    Snapshot,
    compare,
    open_original,
)

A = Interval(date(2026, 1, 1), date(2026, 1, 31))
B = Interval(date(2026, 2, 1), date(2026, 2, 28))


def observation(domain, source, title, day, *, event="1", revision=0, correlation=None):
    ref = EvidenceRef(domain, source, f"version-{revision}", "record")
    return Observation(ref, event, title, date.fromisoformat(day) if day else None, revision, correlation)


@pytest.fixture
def snapshots():
    first = observation("finance", "f1", "Train ticket", "2026-01-03")
    old = observation("documents", "d1", "Apartment handover", "2026-01-30")
    revised = observation("documents", "d1", "Apartment handover", "2026-02-01", revision=1)
    return (
        Snapshot("finance", "complete", (first, first, observation("finance", "f2", "Train ticket", "2026-01-03"))),
        Snapshot("documents", "complete", (old, revised, observation("documents", "d2", "Unknown contract date", None))),
        Snapshot("travel", "partial", (observation("travel", "t1", "Lisbon trip", "2026-02-09", correlation="verified-trip"),)),
        Snapshot("photos", "complete", (observation("photos", "p1", "Lisbon photo", "2026-02-09", correlation="verified-trip"),)),
    )


def test_dedup_without_guessing_and_correction_moves_event_without_counting_a_new_one(snapshots):
    report = compare(snapshots, A, B)
    assert report.first_total == 2  # identical duplicate is one; two separate tickets remain distinct
    assert report.second_total == 2  # corrected document plus explicitly linked trip and photo
    handover = next(e for e in report.second_events if e.current[0].event_id == "1" and e.current[0].evidence.source_id == "d1")
    assert handover.day == date(2026, 2, 1)
    assert len(handover.earlier) == 1 and handover.earlier[0].day == date(2026, 1, 30)
    trip = next(e for e in report.second_events if len(e.current) == 2)
    assert set(trip.domains) == {"photos", "travel"}
    assert report.unresolved_total == 1
    assert ("travel", "partial") in report.coverage


def test_conflicting_dates_are_not_placed_and_missing_dates_are_explicit():
    rows = (
        Snapshot("travel", "complete", (observation("travel", "t1", "Trip", "2026-01-10", correlation="trip"),)),
        Snapshot("photos", "complete", (observation("photos", "p1", "Trip picture", "2026-02-10", correlation="trip"),)),
        Snapshot("documents", "complete", (observation("documents", "d1", "No date", None),)),
    )
    report = compare(rows, A, B)
    assert report.first_total == report.second_total == 0
    assert {e.status for e in report.unresolved} == {"conflict", "unknown"}
    assert next(e for e in report.unresolved if e.status == "conflict").dates == (date(2026, 1, 10), date(2026, 2, 10))


def test_a_current_date_and_an_undated_link_disclose_the_incomplete_date_support():
    rows = (
        Snapshot("travel", "complete", (observation("travel", "t1", "Trip", "2026-01-10", correlation="trip"),)),
        Snapshot("photos", "complete", (observation("photos", "p1", "Image", None, correlation="trip"),)),
    )
    report = compare(rows, A, B)
    assert report.first_total == 1 and report.first_events[0].status == "some_dates_unknown"


def test_filter_and_focus_do_not_change_full_period_totals_within_selected_sources(snapshots):
    report = compare(snapshots, A, B, domains=("finance", "documents"), through=date(2026, 1, 15))
    assert report.first_total == 2 and report.second_total == 1
    assert not report.second_events
    assert report.coverage == (("finance", "complete"), ("documents", "complete"))


def test_unavailable_or_unallowed_inputs_and_omitted_domains_do_not_supply_events(snapshots):
    denied = Snapshot("finance", "not_allowed", snapshots[0].observations)
    unavailable = Snapshot("travel", "unavailable", snapshots[2].observations)
    report = compare((denied, unavailable, snapshots[1]), A, B, domains=("finance", "travel"))
    assert report.first_total == report.second_total == 0
    assert ("finance", "not_allowed") in report.coverage


def test_source_reader_is_called_only_for_a_current_authorised_reference_and_exact_version(snapshots):
    ref = snapshots[0].observations[0].evidence
    called = []

    def reader(value):
        called.append(value)
        return OriginalEvidence(value, "Ticket", "Exact source text")

    assert open_original(snapshots, ref.key, reader).excerpt == "Exact source text"
    assert called == [ref]
    denied = (Snapshot("finance", "not_allowed", snapshots[0].observations),)
    assert open_original(denied, ref.key, reader) is None and called == [ref]
    changed = EvidenceRef(ref.domain, ref.source_id, "new-version", ref.locator)
    assert open_original(snapshots, ref.key, lambda _: OriginalEvidence(changed, "Changed", "New text")) is None


def test_invalid_ranges_and_selection_are_refused(snapshots):
    with pytest.raises(ValueError, match="non-overlapping"):
        compare(snapshots, A, A)
    with pytest.raises(ValueError, match="supported"):
        compare(snapshots, A, B, domains=())
    with pytest.raises(ValueError, match="focus"):
        compare(snapshots, A, B, through=date(2026, 3, 5))
    with pytest.raises(ValueError, match="one valid coverage"):
        compare((*snapshots, snapshots[0]), A, B, domains=DOMAINS)


def test_correction_moving_an_event_out_of_period_a_is_noticed_not_silently_dropped():
    earlier = observation("documents", "d9", "Moved handover", "2026-01-20")
    moved = observation("documents", "d9", "Moved handover", "2026-03-05", revision=1)
    report = compare((Snapshot("documents", "complete", (earlier, moved)),), A, B)
    assert report.first_total == 0 and report.second_total == 0 and report.unresolved_total == 0
    assert any(domain == "corrections" and "1 corrected event(s)" in text for domain, text in report.coverage_notes)
    assert "not counted as separate events" in next(text for domain, text in report.coverage_notes if domain == "corrections")


def test_no_correction_notice_when_a_revision_stays_inside_a_period():
    earlier = observation("documents", "d8", "Kept handover", "2026-01-20")
    revised = observation("documents", "d8", "Kept handover", "2026-01-25", revision=1)
    report = compare((Snapshot("documents", "complete", (earlier, revised)),), A, B)
    assert report.first_total == 1
    assert not any(domain == "corrections" for domain, _ in report.coverage_notes)
