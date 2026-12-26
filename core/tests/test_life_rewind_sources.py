"""Existing local signed-record adapters via representative synthetic transport responses."""

from datetime import date
from html import unescape
from urllib.parse import parse_qs, urlsplit

from atlas_life_rewind_sources import FINANCE, FINANCE_SUMMARY, PHOTOS, TRAVEL, load, read
from atlas_life_rewind_web import page, source_page_for_selection

from atlas_core.life_rewind import Interval

A = Interval(date(2026, 1, 1), date(2026, 1, 31))
B = Interval(date(2026, 2, 1), date(2026, 2, 28))
VALUES = {"compare": "1", "a_from": str(A.start), "a_to": str(A.end), "b_from": str(B.start), "b_to": str(B.end), "travel": "1", "finance": "1"}


class Link:
    def __init__(self):
        self.calls = []
        self.finance_allowed = True
        self.travel_version = 1
        self.photos_allowed = False
        self.photo_date = "2026-01-03T10:00:00+00:00"

    def fetch(self, path):
        self.calls.append(path)
        if path == PHOTOS:
            if not self.photos_allowed:
                return None
            return {
                "state": "metadata_snapshot",
                "total_in_snapshot": 2,
                "input_capped": False,
                "latest": [
                    {"id": "p" + "a" * 24, "kind": "photo", "taken_at": self.photo_date, "date_source": "exif", "size": "100x100", "favourite": False},
                    {
                        "id": "p" + "b" * 24,
                        "kind": "video",
                        "taken_at": "2026-02-02T10:00:00+00:00",
                        "date_source": "file_modified",
                        "size": None,
                        "favourite": False,
                    },
                ],
            }
        if path == TRAVEL:
            return {
                "records": [
                    {
                        "id": "trip1",
                        "title": "Lisbon",
                        "date": "2025-11-01",
                        "version": self.travel_version,
                        "fields": {"starts": "2026-02-01T10:00:00+01:00", "ends": "2026-02-05T10:00:00+01:00"},
                    }
                ],
                "next_cursor": None,
            }
        if path == FINANCE_SUMMARY:
            return {"state": "ready" if self.finance_allowed else "denied", "currency": "EUR", "cash_flow": [{"currency": "EUR"}]}
        raise AssertionError(path)

    def post(self, path, body):
        self.calls.append((path, body))
        assert path == FINANCE and body["currency"] == "EUR"
        if not self.finance_allowed:
            return {"state": "denied"}
        rows = (
            [
                {
                    "record_id": "expense1",
                    "date": "2026-01-03",
                    "amount": "20.00",
                    "kind": "expense",
                    "category": "Travel",
                    "payee": "Train",
                    "label_trimmed": False,
                }
            ]
            if body["month"] == "2026-01"
            else []
        )
        return {"state": "ready", "currency": "EUR", "month": body["month"], "rows": rows, "next": None}


def _query(html, key):
    start = html.index("/today/rewind/source?key=" + key)
    url = unescape(html[start : html.index("'", start)])
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_normal_two_domain_comparison_and_exact_record_open_via_source_link():
    link = Link()

    def loader(domains, a, b):
        return load(link, domains, a, b)

    html = page(VALUES, loader).decode()
    assert "Lisbon" in html and "Train" in html and "Finance · Partial selection" in html
    assert "Open recorded evidence" in html and "Open original evidence" not in html
    assert link.calls == [FINANCE_SUMMARY, (FINANCE, {"month": "2026-01", "currency": "EUR"}), (FINANCE, {"month": "2026-02", "currency": "EUR"}), TRAVEL]
    trip = load(link, ("travel",), A, B)[0].observations[0]
    assert trip.day == date(2026, 2, 1)  # not the record creation date
    query = _query(html, trip.evidence.key)
    opened = source_page_for_selection(query, loader, lambda ref: read(link, ref)).decode()
    assert "Recorded evidence" in opened and "not an original document or receipt" in opened and "starts: 2026-02-01" in opened
    link.travel_version += 1
    assert "unavailable, changed" in source_page_for_selection(query, loader, lambda ref: read(link, ref)).decode()


def test_denied_finance_and_unavailable_photo_document_do_not_read_any_unselected_domain():
    link = Link()
    link.finance_allowed = False
    snapshots = load(link, ("finance", "documents", "photos"), A, B)
    assert [(s.domain, s.state) for s in snapshots] == [("finance", "not_allowed"), ("documents", "unavailable"), ("photos", "unavailable")]
    assert link.calls == [FINANCE_SUMMARY, PHOTOS]


def test_wide_selection_does_not_read_finance_history():
    link = Link()
    huge = Interval(date(2020, 1, 1), date(2025, 12, 31))
    snapshot = load(link, ("finance",), huge, B)[0]
    assert snapshot.state == "partial" and "No finance data read" in snapshot.notice and "12 months in total" in snapshot.notice
    assert link.calls == []


def test_finance_record_reader_rechecks_current_permission():
    link = Link()
    item = load(link, ("finance",), A, B)[0].observations[0]
    assert "amount: 20.00" in read(link, item.evidence).excerpt
    link.finance_allowed = False
    assert read(link, item.evidence) is None


def test_photo_metadata_only_reopens_exact_current_view_without_guessing_capture_date():
    link = Link()
    link.photos_allowed = True
    snapshot = load(link, ("photos",), A, B)[0]
    assert snapshot.state == "partial"
    real, unknown = snapshot.observations
    assert real.day == date(2026, 1, 3) and unknown.day is None
    assert link.calls == [PHOTOS]
    assert "original image/video bytes were not opened" in read(link, real.evidence).excerpt
    link.photo_date = "2026-01-04T10:00:00+00:00"
    assert read(link, real.evidence) is None
    link.photos_allowed = False
    assert read(link, unknown.evidence) is None
    assert load(link, ("photos",), A, B)[0].state == "unavailable"


def test_selected_document_conflicting_or_unknown_event_dates_and_version_binding():
    from atlas_decision_evidence import SelectedCitation

    from atlas_core.life_rewind import compare

    selected = SelectedCitation("task-document-1", 0, "c" * 64)

    class DocumentLink(Link):
        passage = "Event date: 2026-01-03\nMilestone date: 2026-03-05\nDue date: 2026-02-01"
        version = selected.version

        def citation(self, task_id, index):
            self.calls.append((task_id, index))
            return {
                "citation_index": index,
                "text": self.passage,
                "evidence": {"source_type": "documents", "source_id": "doc00001", "version_sha256": self.version, "span": {"start": 0, "end": 100}},
                "version": {"version_sha256": self.version, "dated": "2026-01-03", "dated_kind": "file_modified"},
                "why": {"checked": True},
                "location": {"kind": "whole_source"},
            }

    link = DocumentLink()
    snapshot = load(link, ("documents",), A, B, document=selected)[0]
    result = compare((snapshot,), A, B, domains=("documents",))
    assert result.unresolved[0].status == "conflict" and result.first_total == 0 and result.second_total == 0
    assert set(result.unresolved[0].dates) == {date(2026, 1, 3), date(2026, 3, 5)}
    assert read(link, snapshot.observations[0].evidence, document=selected).excerpt == link.passage
    link.version = "d" * 64
    assert read(link, snapshot.observations[0].evidence, document=selected) is None
    link.version = selected.version
    link.passage = "Due date: 2026-02-01"
    unknown = load(link, ("documents",), A, B, document=selected)[0]
    assert unknown.observations[0].day is None
    before = len(link.calls)
    assert load(link, ("documents",), A, B)[0].state == "unavailable" and len(link.calls) == before


class EmptyLedger(Link):
    def fetch(self, path):
        if path == FINANCE_SUMMARY:
            self.calls.append(path)
            return {"state": "empty", "cash_flow": []}
        return super().fetch(path)


class NoCurrencyLedger(Link):
    def fetch(self, path):
        if path == FINANCE_SUMMARY:
            self.calls.append(path)
            return {"state": "ready", "cash_flow": []}
        return super().fetch(path)


def test_empty_finance_ledger_is_complete_and_claims_no_reads():
    link = EmptyLedger()
    snapshot = load(link, ("finance",), A, B)[0]
    assert snapshot.state == "complete" and snapshot.observations == ()
    assert "no transaction records" in snapshot.notice
    assert "reached" not in snapshot.notice and "Read current signed" not in snapshot.notice
    assert link.calls == [FINANCE_SUMMARY]


def test_finance_summary_with_no_currency_claims_no_coverage():
    link = NoCurrencyLedger()
    snapshot = load(link, ("finance",), A, B)[0]
    assert snapshot.state == "unavailable" and snapshot.observations == ()
    assert "no transactions read" in snapshot.notice
    assert link.calls == [FINANCE_SUMMARY]


class EndlessTravel(Link):
    def fetch(self, path):
        if path.startswith(TRAVEL):
            self.calls.append(path)
            n = len(self.calls)
            record = {"id": f"trip{n}", "title": f"Trip {n}", "version": 1, "fields": {"starts": "2026-02-01T10:00:00+01:00"}}
            return {"records": [record], "next_cursor": f"{n}:{n:020x}"}
        return super().fetch(path)


class RepeatingTravel(Link):
    def fetch(self, path):
        if path.startswith(TRAVEL):
            self.calls.append(path)
            return {"records": [], "next_cursor": "1:" + "a" * 20}
        return super().fetch(path)


class EndlessPhotos(Link):
    def fetch(self, path):
        if path.startswith(PHOTOS):
            self.calls.append(path)
            n = len(self.calls)
            row = {"id": f"p{n:024x}", "kind": "photo", "taken_at": "2026-01-03T10:00:00+00:00", "date_source": "exif", "size": "1x1", "favourite": False}
            # Each page holds one row whose cursor prefix equals the rows seen so far, and the total never runs out.
            return {"state": "metadata_snapshot", "total_in_snapshot": 100, "latest": [row], "next_cursor": f"{n}:{n:064x}"}
        return super().fetch(path)


class EndlessFinance(Link):
    def post(self, path, body):
        self.calls.append((path, body))
        n = sum(isinstance(call, tuple) for call in self.calls)
        return {"state": "ready", "currency": "EUR", "month": body["month"], "rows": [], "next": f"{n}:{n:064x}"}


def test_travel_pagination_stops_at_its_page_budget_and_says_partial():
    link = EndlessTravel()
    snapshot = load(link, ("travel",), A, B)[0]
    assert snapshot.state == "partial" and len(link.calls) == 4
    assert len(snapshot.observations) == 4 and "At most 4 pages" in snapshot.notice


def test_travel_repeating_cursor_is_unavailable_with_no_partial_records():
    link = RepeatingTravel()
    snapshot = load(link, ("travel",), A, B)[0]
    assert snapshot.state == "unavailable" and snapshot.observations == () and len(link.calls) == 2


def test_photo_pagination_stops_at_its_page_budget_and_never_claims_complete_coverage():
    link = EndlessPhotos()
    link.photos_allowed = True
    snapshot = load(link, ("photos",), A, B)[0]
    assert snapshot.state == "partial" and len(link.calls) == 4
    assert len(snapshot.observations) == 4 and "At most 4 saved metadata pages" in snapshot.notice


def test_finance_window_reads_stop_at_the_shared_page_budget_and_say_so():
    link = EndlessFinance()
    snapshot = load(link, ("finance",), A, B)[0]
    assert snapshot.state == "partial" and sum(isinstance(call, tuple) for call in link.calls) == 12
    assert snapshot.observations == () and "Reached the 12-page budget" in snapshot.notice
