"""The owner's Calendar, Contacts, Notes and Photos on macOS as read-only sources: permission is the platform's, asked for only when the owner turns the source on, and nothing is read without it.

Linux uses a fake platform (the seam); the tests marked macOS run the real frameworks on a hosted runner, where no permission has been granted, so they prove the real status calls, the denied path and
the honesty of the answers, not a read of real personal data.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime

import pytest
from test_domains import DomainWorld, started

from atlas_core.access import GRANTED, MISSING, UNKNOWN
from atlas_core.consent import ConsentService
from atlas_core.macos_sources import DOMAINS, MacPermissions, NativeRecords, ObjcPlatform
from atlas_core.records import Record

pytestmark = pytest.mark.criterion(5)
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)


class FakePlatform:
    """SYNTHETIC. Status per domain, and the records each domain would give."""

    def __init__(self, status=GRANTED, records=None):
        self.states = dict.fromkeys(DOMAINS, status)
        self.records = records or {}
        self.requested, self.fetches = [], 0

    def status(self, domain):
        state = self.states[domain]
        if isinstance(state, Exception):
            raise state
        return state

    def request(self, domain):
        self.requested.append(domain)

    def fetch(self, domain, now):
        self.fetches += 1
        if self.states[domain] != GRANTED:
            raise PermissionError(domain)
        return list(self.records.get(domain, []))


class Inner:
    def current(self, source_type):
        return ("inner", source_type)


def event(rid, title, starts):
    return Record(rid, "calendar", starts, title, {"starts": starts, "location": "Clinic Zuid"})


def test_permission_evidence_is_the_platforms_and_anything_unclear_is_unknown():
    platform = FakePlatform()
    provider = MacPermissions(platform, Inner(), lambda: NOW)
    assert provider.current("calendar").state == GRANTED
    platform.states["calendar"] = MISSING
    assert provider.current("calendar").state == MISSING
    platform.states["calendar"] = "something-new"
    assert provider.current("calendar").state == UNKNOWN
    platform.states["calendar"] = OSError("boom")
    assert provider.current("calendar").state == UNKNOWN  # no answer is no evidence
    assert provider.current("documents") == ("inner", "documents")  # other sources keep their own provider


def test_a_denied_or_undecided_permission_gives_an_empty_source_and_a_granted_one_lists_newest_first():
    platform = FakePlatform(records={"calendar": [event("a", "Old", "2026-10-01T09:00:00+00:00"), event("b", "New", "2026-10-30T09:00:00+00:00")]})
    source = NativeRecords(platform, "calendar", lambda: NOW)
    page = source.list_page(None, 10)
    assert [i.message_id for i in page.items] == ["b", "a"] and source.read("b")["subject"] == "New"
    platform.states["calendar"] = MISSING
    assert source.list_page(None, 10).items == [] and source.read("b") is None  # nothing left over from before the permission was lost


@pytest.mark.parametrize("interface", ["signed_handler", "live_socket"])
def test_a_permission_request_is_made_once_per_source_when_the_owner_turns_it_on_and_a_failure_changes_nothing(tmp_path, interface):
    (tmp_path / "w").mkdir()
    world = DomainWorld(tmp_path / "w")
    platform = FakePlatform()
    world.sources["calendar"] = NativeRecords(platform, "calendar", world.clock)
    try:
        core = started(world) if interface == "live_socket" else world.build()
        calls = []
        service = ConsentService(core.designation, core.access, core.indexes, calls.append)
        service.enable(["calendar", "contacts"], "req-0000000001")
        assert calls == ["calendar", "contacts"]
        prior = service.state()["grants"]
        assert service.enable(["calendar", "contacts"], "req-0000000003")["grants"] == prior
        assert calls == ["calendar", "contacts"]
        boom = ConsentService(core.designation, core.access, core.indexes, lambda _s: 1 / 0)
        assert boom.enable(["notes"], "req-0000000002")["grants"]  # the owner's choice stands even if the system could not be asked
    finally:
        world.close()


@pytest.mark.parametrize("interface", ["signed_handler", "live_socket"])
def test_the_owners_calendar_answers_through_the_core_only_under_a_grant_and_the_platform_permission(tmp_path, interface):
    from test_calendar_injection import wait
    from test_first_use_workflow import _api

    from atlas_core.policy import PermissionRevoked

    (tmp_path / "w").mkdir()
    world = DomainWorld(tmp_path / "w")
    platform = FakePlatform(MISSING, {"calendar": [event("c1", "Dentist appointment", "2026-10-20T09:00:00+00:00")]})
    world.sources["calendar"] = NativeRecords(platform, "calendar", world.clock)
    world.os = MacPermissions(platform, world.os, world.clock)
    try:
        core = started(world) if interface == "live_socket" else world.build()
        call = _api(world, core)
        query = {"query": "Dentist appointment", "scope": ["calendar"]}
        assert not call("POST", "/v1/library/search", query)["results"]
        consent = call("POST", "/v1/consent", {"sources": ["calendar"]}, status=201)
        assert any(row["source_type"] == "calendar" and not row["revoked"] for row in consent["grants"])
        index = core.indexes["calendar"]
        if interface == "signed_handler":
            with pytest.raises(PermissionRevoked):
                index.scan()
        assert platform.fetches == 0  # the platform says no: no native records were read
        assert not call("POST", "/v1/library/search", query)["results"]
        platform.states["calendar"] = GRANTED
        if interface == "live_socket":
            wait(core, "calendar")
        else:
            assert index.scan()
            while index.run(20)["pending"]:
                pass
        assert platform.fetches >= 1
        assert call("POST", "/v1/library/search", query)["results"]
        platform.states["calendar"] = MISSING
        assert not call("POST", "/v1/library/search", query)["results"]
    finally:
        world.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="the real frameworks exist only on macOS")
def test_the_real_frameworks_report_a_status_and_refuse_to_read_without_permission():
    platform = ObjcPlatform()
    for domain in DOMAINS:
        state = platform.status(domain)
        assert state in (GRANTED, MISSING, UNKNOWN)
        if state != GRANTED:
            with pytest.raises(PermissionError):
                platform.fetch(domain, NOW)  # denied or undecided: nothing is read
        else:
            try:
                records = platform.fetch(domain, NOW)
            except OSError:
                continue  # the system did not answer in time (Notes can be slow to start): no data and no hang
            assert all(r.domain == domain for r in records)


def test_a_system_that_does_not_answer_is_an_unavailable_source_not_an_empty_one(tmp_path):
    """ATLAS-MAC-090: a transient failure never becomes a successful empty snapshot; only a real denial or a genuinely empty source may empty the index."""
    from conftest import KEY
    from test_mail import AllowAll

    from atlas_core.access import FakeOSPermissions  # noqa: F401
    from atlas_core.mail import MailError, MailIndex

    platform = FakePlatform(records={"notes": [event("n1", "Quote", "2026-10-01T09:00:00+00:00"), event("n2", "Other", "2026-10-02T09:00:00+00:00")]})
    source = NativeRecords(platform, "notes", lambda: NOW)
    index = MailIndex(tmp_path / "n.db", KEY, source, "notes", access=AllowAll())
    index.scan()
    while index.run(10)["pending"]:
        pass
    assert index.coverage()["searched"] == 2
    real_fetch = platform.fetch
    platform.fetch = lambda domain, now: (_ for _ in ()).throw(OSError("notes_timeout"))
    with pytest.raises(MailError):
        index.scan()  # stops before anything is written
    assert index.coverage()["searched"] == 2 and index.coverage()["complete"] is False  # nothing lost, and the scan is not reported finished
    platform.fetch = lambda domain, now: (_ for _ in ()).throw(PermissionError("notes"))
    index.scan()  # an explicit denial is an empty source: the access layer withdraws the grant and the derived data goes
    platform.fetch = real_fetch
    platform.records["notes"] = []  # a genuinely empty source after a successful read
    index.scan()
    assert index.coverage()["searched"] == 0 and index.coverage()["complete"] is True


def test_native_photo_filter_uses_exact_utc_month_boundaries_and_literal_values():
    from atlas_core.macos_sources import _photo_filter

    expr, args = _photo_filter(NOW, {"month": "2025-12", "kind": "video", "favourite": "true", "item": "opaque"})
    assert expr == "creationDate <= %@ AND creationDate >= %@ AND creationDate < %@ AND mediaType == %@ AND favorite == YES"
    assert args == [NOW, datetime(2025, 12, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC), 2]
    expr, args = _photo_filter(NOW, {"month": "2024-02"})
    assert "favorite" not in expr
    assert args == [NOW, datetime(2024, 2, 1, tzinfo=UTC), datetime(2024, 3, 1, tzinfo=UTC), 1, 2]


def test_native_photo_adapter_forwards_only_supported_filter_values():
    platform = FakePlatform()
    observed = []

    def photo_metadata(now, filters):
        observed.append((now, filters))
        return []

    platform.photo_metadata = photo_metadata
    native = NativeRecords(platform, "photos", lambda: NOW)
    assert native.photo_metadata_snapshot({"month": "2024-02", "kind": "photo", "cursor": "opaque", "item": "private"}) == []
    assert observed == [(NOW, {"month": "2024-02", "kind": "photo"})] and platform.fetches == 0


def test_photokit_gets_filters_and_limit_before_reading_any_asset(monkeypatch):
    from types import SimpleNamespace

    from atlas_core.macos_sources import MAX_RECORDS

    seen = []
    options = SimpleNamespace(
        setFetchLimit_=lambda value: seen.append(("limit", value)),
        setPredicate_=lambda value: seen.append(("predicate", value)),
        setSortDescriptors_=lambda value: seen.append(("sort", value)),
    )

    def fetch(given):
        assert given is options
        assert seen[:2] == [("limit", MAX_RECORDS), ("predicate", ("creationDate <= %@ AND mediaType == %@ AND favorite == YES", [NOW.timestamp(), 2]))]
        seen.append(("fetch", True))
        return SimpleNamespace(count=lambda: 0)

    platform = ObjcPlatform.__new__(ObjcPlatform)
    platform.status = lambda _domain: MISSING
    platform._sort_descriptor = SimpleNamespace(sortDescriptorWithKey_ascending_=lambda key, order: (key, order))
    platform._ph = SimpleNamespace(
        PHFetchOptions=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: options)),
        PHAsset=SimpleNamespace(fetchAssetsWithOptions_=fetch),
        PHPhotoLibrary=SimpleNamespace(authorizationStatusForAccessLevel_=lambda _level: 3),
        PHAccessLevelReadWrite=2,
    )
    monkeypatch.setitem(
        sys.modules,
        "Foundation",
        SimpleNamespace(
            NSDate=SimpleNamespace(dateWithTimeIntervalSince1970_=float),
            NSPredicate=SimpleNamespace(predicateWithFormat_argumentArray_=lambda pattern, args: (pattern, args)),
        ),
    )
    with pytest.raises(PermissionError):
        platform.photo_metadata(NOW, {"kind": "video", "favourite": "true"})
    assert not seen
    platform.status = lambda _domain: GRANTED
    assert platform.photo_metadata(NOW, {"kind": "video", "favourite": "true"}) == []
    assert seen[-2:] == [("sort", [("creationDate", False)]), ("fetch", True)]

    seen.clear()
    platform._ph.PHPhotoLibrary.authorizationStatusForAccessLevel_ = lambda _level: 4
    expected = ("predicate", ("mediaType == %@ OR mediaType == %@", [1, 2]))

    def empty_limited_snapshot(given):
        assert given is options and seen[1] == expected
        return SimpleNamespace(count=lambda: 0)

    platform._ph.PHAsset.fetchAssetsWithOptions_ = empty_limited_snapshot
    snapshot = NativeRecords(platform, "photos", lambda: NOW).list_page(None, 100)
    assert snapshot.items == [] and snapshot.coverage_limited


@pytest.mark.parametrize(("domain", "count", "limited"), [("calendar", 1, True), ("notes", 2, True), ("notes", 1, False)])
def test_bounded_platform_snapshot_does_not_make_search_claim_full_coverage(tmp_path, monkeypatch, domain, count, limited):
    from conftest import KEY
    from test_mail import AllowAll

    from atlas_core import macos_sources
    from atlas_core.mail import MailIndex

    monkeypatch.setattr(macos_sources, "MAX_RECORDS", 2)
    fields = {"starts": NOW.isoformat()} if domain == "calendar" else {"text": "ordinary note"}
    rows = [Record(f"record-{i}", domain, NOW.isoformat(), f"Item {i}", fields) for i in range(count)]
    platform = FakePlatform(records={domain: rows})
    source = NativeRecords(platform, domain, lambda: NOW)
    with_index = MailIndex(tmp_path / "native-source.db", KEY, source, domain, access=AllowAll())
    try:
        assert with_index.scan()
        with_index.run(10)
        state = with_index.coverage()
        assert state["searched"] == count and state["pending"] == 0
        assert state["complete"] is not limited and state["scan_complete"] is not limited
        from atlas_core.coverage import build_coverage, required_limitations

        scope = build_coverage([domain], {domain: with_index.coverage}, NOW)
        if limited:
            assert scope["state"] == "partial" and scope["total"] is None
            assert scope["sources"] == [{"source_type": domain, "state": "partial", "searched": count, "total": None}]
            assert required_limitations(scope) == ["partial_work"]
        else:
            assert scope["state"] == "complete" and scope["total"] == count
    finally:
        with_index.close()


def test_native_notes_reports_hidden_rows_and_shortened_text_even_below_output_count(monkeypatch):
    from atlas_core import macos_sources
    from atlas_core.mail import MailError

    monkeypatch.setattr(macos_sources, "MAX_RECORDS", 2)
    monkeypatch.setattr(macos_sources, "MAX_NOTE_TEXT", 8)
    good = {"id": "safe", "name": "Ordinary title", "text": "nice"}
    platform = ObjcPlatform.__new__(ObjcPlatform)
    platform.status = lambda _domain: GRANTED
    output = ""

    def script(request):
        assert ".slice(0,3)" in request and ".slice(0,9)" in request
        return output

    platform._script = script
    source = NativeRecords(platform, "notes", lambda: NOW)

    for rows, limited in (
        ([good], False),
        ([{**good, "text": "a" * 9}], True),
        ([good, {**good, "id": "missing", "text": ""}], True),
        ([good, {**good, "text": "other"}], True),
        ([good, {**good, "text": ""}, {**good, "id": "outside"}], True),
        ([], False),
    ):
        output = json.dumps(rows)
        assert source.list_page(None, 100).coverage_limited is limited
    for malformed in ("", "null", "[42]"):
        output = malformed
        with pytest.raises(MailError, match="source_unavailable"):
            source.list_page(None, 100)


def test_source_index_does_not_claim_complete_notes_when_an_individual_note_was_shortened(tmp_path, monkeypatch):
    from conftest import KEY
    from test_mail import AllowAll

    from atlas_core import macos_sources
    from atlas_core.mail import MailIndex

    monkeypatch.setattr(macos_sources, "MAX_NOTE_TEXT", 8)
    platform = ObjcPlatform.__new__(ObjcPlatform)
    platform.status = lambda _domain: GRANTED
    platform._script = lambda _script: json.dumps([{"id": "safe", "name": "Ordinary title", "text": "a" * 9}])
    index = MailIndex(tmp_path / "notes.db", KEY, NativeRecords(platform, "notes", lambda: NOW), "notes", access=AllowAll())
    try:
        assert index.scan()
        index.run(10)
        coverage = index.coverage()
        assert coverage["searched"] == 1 and coverage["pending"] == 0
        assert coverage["coverage_limited"] and not coverage["complete"]
    finally:
        index.close()


def test_native_contacts_does_not_present_truncated_or_failed_enumeration_as_complete(monkeypatch):
    from types import SimpleNamespace

    from atlas_core import macos_sources
    from atlas_core.mail import MailError

    monkeypatch.setattr(macos_sources, "MAX_RECORDS", 2)
    phone = "1" * 201

    def person(name, ident, number=""):
        def phones():
            return [SimpleNamespace(value=lambda: SimpleNamespace(stringValue=lambda: number))] if number else []

        return SimpleNamespace(
            givenName=lambda: name,
            familyName=lambda: "",
            identifier=lambda: ident,
            organizationName=lambda: "",
            jobTitle=lambda: "",
            emailAddresses=list,
            phoneNumbers=phones,
        )

    records, successful = [person("Owner", "one")], True

    def enumerate_contacts(_request, _error, callback):
        for contact in records:
            callback(contact, None)
        return successful, None

    keys = {f"CNContact{label}Key": label for label in ("GivenName", "FamilyName", "OrganizationName", "JobTitle", "EmailAddresses", "PhoneNumbers")}
    fetch_request = SimpleNamespace(alloc=lambda: SimpleNamespace(initWithKeysToFetch_=tuple))
    store = SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: SimpleNamespace(enumerateContactsWithFetchRequest_error_usingBlock_=enumerate_contacts)))
    platform = ObjcPlatform.__new__(ObjcPlatform)
    platform.status = lambda _domain: GRANTED
    platform._cn = SimpleNamespace(CNContactFetchRequest=fetch_request, CNContactStore=store, **keys)
    source = NativeRecords(platform, "contacts", lambda: NOW)
    assert not source.list_page(None, 100).coverage_limited
    for revised in ([person("Owner", "one", phone)], [person("Owner", "one"), person("", "missing"), person("Later", "three")]):
        records = revised
        assert source.list_page(None, 100).coverage_limited
    successful = False
    with pytest.raises(MailError, match="source_unavailable"):
        source.list_page(None, 100)


def test_settings_marks_a_finished_bounded_calendar_snapshot_without_claiming_a_total(tmp_path):
    from atlas_core.contracts import validate

    platform = FakePlatform(records={"calendar": [event("c1", "An appointment", NOW.isoformat())]})
    world = DomainWorld(tmp_path)
    world.sources["calendar"] = NativeRecords(platform, "calendar", world.clock)
    try:
        core = world.build()
        world.enable(core, "calendar")
        index = core.indexes["calendar"]
        index.scan()
        index.run(10)
        status = core.consent.index_status()
        validate("IndexStatus", status, version="1.1")
        assert status["state"] == "needs_attention" and status["total"] is None
        found = [row for row in status["sources"] if row["source_type"] == "calendar"]
        assert len(found) == 1 and found[0]["coverage_limited"] and found[0]["indexed"] == 1 and found[0]["pending"] == 0
    finally:
        world.close()


def test_calendar_window_is_reported_from_the_scan_not_inferred_from_appointments(tmp_path):
    from test_first_use_workflow import _api

    from atlas_core.contracts import validate
    from atlas_core.macos_sources import EVENT_WINDOW

    platform = FakePlatform(records={"calendar": [event("c1", "An appointment", NOW.isoformat())]})
    world = DomainWorld(tmp_path)
    world.clock.now = NOW
    world.sources["calendar"] = NativeRecords(platform, "calendar", world.clock)
    try:
        core = world.build()
        world.enable(core, "calendar")
        index = core.indexes["calendar"]
        index.scan()
        index.run(10)
        expected = {
            "starts_at": (NOW - EVENT_WINDOW[0]).isoformat().replace("+00:00", "Z"),
            "ends_at": (NOW + EVENT_WINDOW[1]).isoformat().replace("+00:00", "Z"),
        }
        world.clock.advance(86_400)
        call = _api(world, core)
        status = call("GET", "/v1/index/status")
        validate("IndexStatus", status, "1.1")
        assert status["sources"][0]["coverage_window"] == expected
        result = call("POST", "/v1/library/search", {"query": "appointment", "scope": ["calendar"]})
        validate("LibraryResult", result, "1.1")
        assert result["state"] == "partial" and result["coverage"][0]["coverage_window"] == expected
        assert status["sources"][0]["coverage_limited"] and not result["coverage"][0]["complete"]
        core.designation.withdraw("calendar", "calendar-coverage-withdrawal")
        assert call("GET", "/v1/index/status")["sources"] == []
        assert call("POST", "/v1/library/search", {"query": "appointment", "scope": ["calendar"]})["coverage"] == []
    finally:
        world.close()


def test_eventkit_nil_is_not_an_empty_successful_calendar_snapshot(monkeypatch):
    from types import SimpleNamespace

    device = ObjcPlatform.__new__(ObjcPlatform)
    store = SimpleNamespace(
        predicateForEventsWithStartDate_endDate_calendars_=lambda *_: object(),
        eventsMatchingPredicate_=lambda _: None,
    )
    device._ek = SimpleNamespace(EKEventStore=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: store)))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSDate=SimpleNamespace(dateWithTimeIntervalSince1970_=lambda value: value)))
    with pytest.raises(OSError, match="calendar_unavailable"):
        device._events(NOW)
    store.eventsMatchingPredicate_ = lambda _: []
    assert device._events(NOW) == []


def test_calendar_keeps_recurring_occurrences_and_raw_identity_distinct_without_exposing_provider_ids(monkeypatch):
    from types import SimpleNamespace

    device = ObjcPlatform.__new__(ObjcPlatform)

    def occurrence(identity, title, starts):
        def stamp(value):
            return SimpleNamespace(timeIntervalSince1970=lambda: value)

        return SimpleNamespace(
            eventIdentifier=lambda: identity,
            title=lambda: title,
            startDate=lambda: stamp(starts),
            endDate=lambda: stamp(starts + 3_600),
            location=lambda: None,
            attendees=list,
            notes=lambda: None,
        )

    start = NOW.timestamp()
    rows = [
        occurrence("provider/id", "First recurrence", start),
        occurrence("provider/id", "Second recurrence", start + 86_400),
        occurrence("provider:id", "Different event", start),
        occurrence("duplicate", "First inconsistent version", start),
        occurrence("duplicate", "Second inconsistent version", start),
        occurrence("identical", "Stable duplicate", start),
        occurrence("identical", "Stable duplicate", start),
        occurrence(None, "No identity", start),
    ]
    store = SimpleNamespace(
        predicateForEventsWithStartDate_endDate_calendars_=lambda *_: object(),
        eventsMatchingPredicate_=lambda _: iter(rows),
    )
    device._ek = SimpleNamespace(EKEventStore=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: store)))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSDate=SimpleNamespace(dateWithTimeIntervalSince1970_=lambda value: value)))
    received = device._events(NOW)
    assert {row.title for row in received} == {"First recurrence", "Second recurrence", "Different event", "Stable duplicate"}
    assert len({row.record_id for row in received}) == 4 and all(row.record_id.startswith("cal-") for row in received)
    assert "provider/id" not in repr(received) and "provider:id" not in repr(received)
    edited = occurrence("provider/id", "Renamed recurrence", start)
    rows[0] = edited
    updated = next(row for row in device._events(NOW) if row.title == "Renamed recurrence")
    assert updated.record_id == next(row for row in received if row.title == "First recurrence").record_id


def test_native_notes_refuse_conflicting_records_and_do_not_invent_a_date(monkeypatch):
    platform = ObjcPlatform.__new__(ObjcPlatform)
    platform.status = lambda _domain: GRANTED
    inputs = [
        {"id": "id/with/punctuation", "name": "First", "text": "first body"},
        {"id": "id:with:punctuation", "name": "Second", "text": "second body", "modified": "2026-10-19T13:05:00+02:00"},
        {"id": "same", "name": "Bad duplicate one", "text": "third body", "modified": "malformed"},
        {"id": "same", "name": "Bad duplicate two", "text": "fourth body"},
    ]
    monkeypatch.setattr(platform, "_script", lambda _: json.dumps(inputs))
    result = platform.fetch_snapshot("notes", NOW)
    assert result.limited and {r.title for r in result.records} == {"First", "Second"}
    first, second = result.records
    assert first.date == "" and second.date == "2026-10-19T11:05:00+00:00"
    assert first.record_id != second.record_id and "punctuation" not in repr(result.records)


def test_a_readable_undated_note_is_searchable_but_never_uses_the_scan_time_as_evidence(tmp_path, monkeypatch):
    from conftest import KEY
    from test_mail import AllowAll

    from atlas_core.mail import MailIndex

    platform = ObjcPlatform.__new__(ObjcPlatform)
    platform.status = lambda _domain: GRANTED
    monkeypatch.setattr(platform, "_script", lambda _: json.dumps([{"id": "safe", "name": "Fixture", "text": "searchable violet note"}]))
    index = MailIndex(tmp_path / "notes.db", KEY, NativeRecords(platform, "notes", lambda: NOW), "notes", access=AllowAll())
    try:
        assert index.scan()
        index.run(20)
        report = index.coverage()
        assert report["searched"] == report["missing_timestamps"] == 1
        assert report["newest_ts"] is None
        found = index.search("notes", "violet")
        assert found
        source = index.get(found[0]["evidence"]["source_id"])
        assert source is not None and "Date: Not recorded" in source.text and NOW.date().isoformat() not in source.text
        assert source.dated is None
    finally:
        index.close()
