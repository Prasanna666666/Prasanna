"""Normal component requests with synthetic source snapshots; no network or private records."""

from datetime import date

from atlas_life_rewind_web import ROUTE, SOURCE_ROUTE, page, source_page

from atlas_core.life_rewind import EvidenceRef, Interval, Observation, OriginalEvidence, Snapshot


def _records():
    ref = EvidenceRef("finance", "f1", "a" * 64, "receipt row 1")
    title = "Train ticket"
    event = Observation(ref, "ticket", title, date(2026, 1, 10))
    travel = Observation(EvidenceRef("travel", "trip1", "b" * 64, "itinerary"), "trip", "Lisbon trip", date(2026, 2, 4))
    return (Snapshot("finance", "complete", (event,)), Snapshot("travel", "partial", (travel,)))


VALUES = {"compare": "1", "a_from": "2026-01-01", "a_to": "2026-01-31", "b_from": "2026-02-01", "b_to": "2026-02-28", "finance": "1", "travel": "1"}


def test_normal_two_period_workflow_and_filter_from_today():
    called = []

    def loader(domains, a, b):
        called.append((domains, a, b))
        return _records()

    start = page({}, loader).decode()
    assert "Today</a> / Life Rewind" in start and "No sources have been read" in start
    assert f"action='{ROUTE}'" in start and called == []
    result = page(VALUES, loader).decode()
    assert "Train ticket" in result and "Lisbon trip" in result and "Partial selection" in result
    assert result.count("Distinct dated events in the supplied selection") == 2
    assert called == [(("finance", "travel"), Interval(date(2026, 1, 1), date(2026, 1, 31)), Interval(date(2026, 2, 1), date(2026, 2, 28)))]
    filtered = page({**VALUES, "travel": "0"}, loader).decode()
    assert "Train ticket" in filtered and "Lisbon trip" not in filtered
    focused = page({**VALUES, "through": "2026-01-31"}, loader).decode()
    assert "Train ticket" in focused and "Lisbon trip" not in focused
    assert "counts use both full periods" in focused


def test_source_link_opens_exact_original_and_does_not_show_changed_record():
    snaps = _records()
    ref = snaps[0].observations[0].evidence
    result = page(VALUES, lambda *_: snaps).decode()
    assert f"{SOURCE_ROUTE}?key={ref.key}" in result

    def reader(value):
        return OriginalEvidence(value, "Original receipt", "Train ticket: €15.00")

    opened = source_page(snaps, ref.key, reader).decode()
    assert "Train ticket: €15.00" in opened and ref.version in opened
    refused = source_page((Snapshot("finance", "not_allowed"),), ref.key, reader).decode()
    assert "no longer permitted" in refused and "€15.00" not in refused


def test_invalid_date_filters_do_not_read_any_sources():
    def unexpected(*_):
        raise AssertionError("Invalid request must not read sources")

    invalid = page({**VALUES, "b_from": "2026-01-01"}, unexpected).decode()
    assert "non-overlapping date ranges" in invalid


def test_unavailable_sources_not_claimed_complete():
    result = page(VALUES, lambda *_: (Snapshot("finance", "unavailable"),)).decode()
    assert "Finance · Unavailable" in result and "Travel · Unavailable" in result
    assert "No dated events shown" in result


def test_source_label_registry_matches_policy_and_coverage_reasons_are_escaped():
    from atlas_life_rewind_web import LABELS

    from atlas_core.life_rewind import DOMAIN_LABELS, DOMAINS
    from atlas_core.rules import load_rules

    assert LABELS == DOMAIN_LABELS == load_rules().raw["life_rewind_domains"]
    assert tuple(LABELS) == DOMAINS
    html = page(VALUES, lambda *_: (Snapshot("finance", "partial", notice="<unread>"),)).decode()
    assert "&lt;unread&gt;" in html and "<unread>" not in html
