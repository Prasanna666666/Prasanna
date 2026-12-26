"""Existing local signed-record adapters via representative synthetic transport responses."""

from datetime import date
from html import unescape
from urllib.parse import parse_qs, urlsplit

from atlas_decision_evidence import MAX_PASSAGE
from atlas_life_rewind_sources import FINANCE, FINANCE_SUMMARY, PHOTOS, TRAVEL, load, read
from atlas_life_rewind_web import page, source_page_for_selection

from atlas_core.life_rewind import EvidenceRef, Interval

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


class DuplicatePhotoPage(EndlessPhotos):
    """The second page repeats the first page's identity, so the selection is unusable."""

    def fetch(self, path):
        if path.startswith(PHOTOS):
            self.calls.append(path)
            row = {"id": "p" + "a" * 24, "kind": "photo", "taken_at": "2026-01-03T10:00:00+00:00", "date_source": "exif", "size": "1x1", "favourite": False}
            cursor = "1:" + "c" * 64 if len(self.calls) == 1 else None
            return {"state": "metadata_snapshot", "total_in_snapshot": 2, "latest": [row], "next_cursor": cursor}
        return super().fetch(path)


class CountChangesPhotos(Link):
    """A second page that reports a different snapshot total is a changed selection."""

    def fetch(self, path):
        if path.startswith(PHOTOS):
            self.calls.append(path)
            row = {"id": "p" + "a" * 24, "kind": "photo", "taken_at": "2026-01-03T10:00:00+00:00", "date_source": "exif", "size": "1x1", "favourite": False}
            if len(self.calls) == 1:
                return {"state": "metadata_snapshot", "total_in_snapshot": 2, "latest": [row], "next_cursor": "1:" + "c" * 64}
            return {"state": "metadata_snapshot", "total_in_snapshot": 3, "latest": [{**row, "id": "p" + "b" * 24}], "next_cursor": None}
        return super().fetch(path)


class ShortPhotoPage(Link):
    """A page with no next cursor that holds fewer rows than the snapshot total is not complete."""

    def fetch(self, path):
        if path.startswith(PHOTOS):
            self.calls.append(path)
            row = {"id": "p" + "a" * 24, "kind": "photo", "taken_at": "2026-01-03T10:00:00+00:00", "date_source": "exif", "size": "1x1", "favourite": False}
            return {"state": "metadata_snapshot", "total_in_snapshot": 2, "latest": [row], "next_cursor": None}
        return super().fetch(path)


def test_photo_selection_with_duplicate_or_changed_pages_is_unavailable_with_no_partial_rows():
    for link in (DuplicatePhotoPage(), CountChangesPhotos(), ShortPhotoPage()):
        link.photos_allowed = True
        snapshot = load(link, ("photos",), A, B)[0]
        assert snapshot.state == "unavailable" and snapshot.observations == ()
        assert "no earlier versions were read" in snapshot.notice


class MalformedTravel(Link):
    def fetch(self, path):
        if path == TRAVEL:
            self.calls.append(path)
            good = super().fetch(path)["records"][0]
            bad = {"id": "bad1", "title": "Untyped version", "version": "1", "fields": {"starts": "2026-02-02T10:00:00+01:00"}}
            return {"records": [good, bad], "next_cursor": None}
        return super().fetch(path)


class DuplicatedTravel(Link):
    def fetch(self, path):
        if path == TRAVEL:
            self.calls.append(path)
            good = super().fetch(path)["records"][0]
            return {"records": [good, dict(good)], "next_cursor": None}
        return super().fetch(path)


def test_malformed_travel_row_marks_selection_partial_and_is_not_shown():
    from atlas_core.life_rewind import compare

    snapshot = load(MalformedTravel(), ("travel",), A, B)[0]
    assert snapshot.state == "partial" and [o.event_id for o in snapshot.observations] == ["trip1"]
    assert compare((snapshot,), A, B, domains=("travel",)).second_total == 1


def test_duplicate_travel_record_in_one_selection_is_not_double_counted():
    from atlas_core.life_rewind import compare

    snapshot = load(DuplicatedTravel(), ("travel",), A, B)[0]
    result = compare((snapshot,), A, B, domains=("travel",))
    assert snapshot.state == "complete" and result.second_total == 1 and result.first_total == 0


class LaterFinanceDenied(Link):
    def post(self, path, body):
        if body["month"] == "2026-02":
            self.calls.append((path, body))
            return {"state": "denied"}
        return super().post(path, body)


def test_finance_denial_in_a_later_window_withholds_the_earlier_window_reads():
    link = LaterFinanceDenied()
    snapshot = load(link, ("finance",), A, B)[0]
    assert snapshot.state == "not_allowed" and snapshot.observations == ()
    assert "earlier reads in this comparison were withheld" in snapshot.notice
    assert [call[1]["month"] for call in link.calls if isinstance(call, tuple)] == ["2026-01", "2026-02"]


class ChangedFinance(Link):
    payee = "Train"

    def post(self, path, body):
        reply = super().post(path, body)
        for row in reply["rows"]:
            row["payee"] = self.payee
        return reply


def test_finance_original_rejects_a_changed_row_and_a_malformed_locator_without_reading():
    link = ChangedFinance()
    item = load(link, ("finance",), A, B)[0].observations[0]
    link.payee = "Tram"
    assert read(link, item.evidence) is None
    calls = len(link.calls)
    bad = EvidenceRef("finance", "expense1", item.evidence.version, "2026-01 · EURO · transaction record view", "record_view")
    assert read(link, bad) is None and len(link.calls) == calls


def test_travel_original_rejects_a_record_that_is_no_longer_in_the_selection():
    from atlas_core.life_rewind import EvidenceRef as Ref

    link = Link()
    gone = Ref("travel", "trip-removed", "1", "Saved trip record", "record_view")
    assert read(link, gone) is None


class DocumentLinkStrict(Link):
    def __init__(self, **changes):
        super().__init__()
        self.changes = changes

    def citation(self, task_id, index):
        self.calls.append((task_id, index))
        detail = {
            "citation_index": index,
            "text": "Event date: 2026-01-03",
            "evidence": {"source_type": "documents", "source_id": "doc00001", "version_sha256": "c" * 64, "span": {"start": 0, "end": 10}},
            "version": {"version_sha256": "c" * 64},
            "why": {"checked": True},
            "location": {"kind": "whole_source"},
        }
        detail.update(self.changes)
        return detail


def test_selected_document_with_wrong_source_index_or_unchecked_status_is_unavailable():
    from atlas_decision_evidence import SelectedCitation

    selected = SelectedCitation("task-document-2", 0, "c" * 64)
    cases = (
        {"evidence": {"source_type": "email", "source_id": "m1", "version_sha256": "c" * 64, "span": {}}},
        {"citation_index": 1},
        {"why": {"checked": False}},
        {"text": "x" * (MAX_PASSAGE + 1)},
    )
    for change in cases:
        link = DocumentLinkStrict(**change)
        snapshot = load(link, ("documents",), A, B, document=selected)[0]
        assert snapshot.state == "unavailable" and snapshot.observations == (), change
        assert read(link, EvidenceRef("documents", "doc00001", selected.version, "x", "original"), document=selected) is None


def test_document_original_rejects_a_reference_outside_the_checked_passage():
    from atlas_decision_evidence import SelectedCitation

    selected = SelectedCitation("task-document-3", 0, "c" * 64)
    link = DocumentLinkStrict()
    assert read(link, EvidenceRef("documents", "doc00001", selected.version, "not in passage", "original"), document=selected) is None
