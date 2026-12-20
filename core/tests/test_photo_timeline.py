"""A signed, grant-checked owner timeline contains metadata only."""

import json
from http import HTTPStatus

from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.records import InMemoryRecords, Record

PATH = "/v1/photos/timeline"
DEFAULT_TEST_ASSETS = 2


def read(world, core, client="client-mac-0001", *, query=""):
    target = PATH + query
    headers = sign_request(world.key, client, "GET", target, b"", world.clock(), version="1.1")
    reply = core.api.handle(Request("GET", target, headers))
    return reply.status, json.loads(reply.body)


class Photos(InMemoryRecords):
    calls = 0

    def metadata_snapshot(self):
        self.calls += 1
        return list(self.records.values())


def record(label, when, kind="photo", **extras):
    return Record(label, "photos", when, "PRIVATE TITLE", {"taken": when, "kind": kind, **extras})


def test_owner_only_timeline_sorts_by_utc_and_leaves_native_id_and_title_local(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register("phone-device-0001", world.key.public_key(), owner=False)
    private_id = "private-photo-id-345"
    source = Photos(
        "photos",
        [
            record(private_id, "2026-10-12T08:00:00Z", size="4032x3024", favourite="yes"),
            record("other-photo-id", "2026-10-12T02:25:00-03:00", kind="video", size="1920x1080"),
            record("not-yet", "2099-10-12T08:00:00Z"),
            record("no-zone", "2026-10-12T08:00:00"),
        ],
    )
    world.sources["photos"] = source
    core = world.build()
    try:
        assert read(world, core)[0] == HTTPStatus.FORBIDDEN and source.calls == 0
        world.enable(core, "photos")
        assert read(world, core, "phone-device-0001")[0] == HTTPStatus.FORBIDDEN and source.calls == 0
        status, timeline = read(world, core)
        assert status == HTTPStatus.OK and timeline["total_in_snapshot"] == DEFAULT_TEST_ASSETS and source.calls == 1
        assert timeline["months"] == [{"month": "2026-10", "photos": 1, "videos": 1}]
        assert [row["kind"] for row in timeline["latest"]] == ["photo", "video"]
        assert timeline["latest"][0]["favourite"] and timeline["latest"][1]["taken_at"] == "2026-10-12T05:25:00+00:00"
        assert private_id not in repr(timeline) and "PRIVATE TITLE" not in repr(timeline)
    finally:
        world.close()


def test_timeline_discards_snapshot_if_photos_access_ends_during_read(tmp_path, monkeypatch):
    world = DomainWorld(tmp_path)
    source = Photos("photos", [record("photo-one", "2026-10-12T08:00:00Z")])
    world.sources["photos"] = source
    core = world.build()
    try:
        world.enable(core, "photos")
        original = source.metadata_snapshot

        def withdraw_and_read():
            rows = original()
            core.designation.withdraw("photos", "withdraw-before-photo-timeline")
            return rows

        monkeypatch.setattr(source, "metadata_snapshot", withdraw_and_read)
        status, payload = read(world, core)
        assert status == HTTPStatus.FORBIDDEN and "latest" not in payload and source.calls == 1
    finally:
        world.close()


def test_timeline_search_filters_full_bounded_snapshot_before_recent_limit(tmp_path):
    world = DomainWorld(tmp_path)
    rows = [record(f"photo-{i}", "2026-10-12T08:00:00Z") for i in range(110)]
    rows += [record("earlier", "2026-08-01T10:00:00Z", kind="video", favourite="yes")]
    source = Photos("photos", rows)
    world.sources["photos"] = source
    core = world.build()
    try:
        world.enable(core, "photos")
        assert all(row["kind"] == "photo" for row in read(world, core)[1]["latest"])
        status, filtered = read(world, core, query="?month=2026-08&kind=video&favourite=true")
        assert status == HTTPStatus.OK and filtered["total_in_snapshot"] == 1
        assert filtered["latest"][0]["kind"] == "video"
        assert filtered["months"] == [{"month": "2026-08", "photos": 0, "videos": 1}]
        calls = source.calls
        for query in ("?month=2026-13", "?kind=photo&kind=video", "?favourite=false", "?private=uri", "?month="):
            assert read(world, core, query=query)[0] == HTTPStatus.BAD_REQUEST
        assert source.calls == calls
    finally:
        world.close()


def test_exact_native_identifier_maps_to_the_swift_preview_fixture(tmp_path):
    from atlas_core.macos_sources import photo_record_id

    world = DomainWorld(tmp_path)
    original = "01234567-89AB-CDEF/L0/001"
    lookalike = "01234567-89AB-CDEF_L0_001"
    world.sources["photos"] = Photos(
        "photos",
        [
            record(photo_record_id(original), "2026-10-12T08:00:00Z"),
            record(photo_record_id(lookalike), "2026-10-12T07:00:00Z"),
        ],
    )
    core = world.build()
    try:
        world.enable(core, "photos")
        code, reply = read(world, core)
        assert code == HTTPStatus.OK
        first, second = reply["latest"]
        assert first["id"] == "pc69843226c1fb371d53ffe02" and second["id"] != first["id"]
        assert original not in repr(reply) and lookalike not in repr(reply)
    finally:
        world.close()


def test_page_tokens_bind_matching_photo_metadata_filters_and_owner_grant(monkeypatch):
    from datetime import UTC, datetime

    import pytest

    from atlas_core import photo_timeline
    from atlas_core.records import Record

    monkeypatch.setattr(photo_timeline, "MAX_RECENT", 2)
    now = datetime(2026, 12, 12, tzinfo=UTC)
    rows = [
        Record(f"photo-{day}", "photos", f"2026-12-0{day}", "Test", {"taken": f"2026-12-0{day}T08:00:00+00:00", "kind": "photo", "favourite": "yes"})
        for day in range(1, 5)
    ]
    report = photo_timeline.timeline(rows, "photos", now, {"favourite": "true"}, grant="original")
    page = {"cursor": report["next_cursor"], "favourite": "true"}
    second = photo_timeline.timeline(rows, "photos", now, page, grant="original")
    assert report["total_in_snapshot"] == second["total_in_snapshot"] == 4 and second["offset"] == 2
    assert {row["id"] for row in report["latest"]}.isdisjoint(row["id"] for row in second["latest"])
    target = second["latest"][0]
    assert photo_timeline.timeline(rows, "photos", now, {"item": target["id"]}, grant="original")["latest"] == [target]
    with pytest.raises(photo_timeline.PhotoPageChanged):
        photo_timeline.timeline(rows, "photos", now, page, grant="renewed")
    with pytest.raises(photo_timeline.PhotoPageChanged):
        photo_timeline.timeline(rows[:-1], "photos", now, page, grant="original")
    with pytest.raises(photo_timeline.PhotoPageChanged):
        photo_timeline.timeline(rows, "photos", now, {"cursor": report["next_cursor"]}, grant="original")


def test_snapshot_scan_paging_rejects_late_change_behind_unchanged_first_page(tmp_path):
    import urllib.parse

    world = DomainWorld(tmp_path)
    rows = [record(f"photo-{i}", "2026-10-12T08:00:00Z", favourite="yes") for i in range(225)]
    source = Photos("photos", rows)
    world.sources["photos"] = source
    core = world.build()
    query = "?kind=photo&favourite=true"
    try:
        world.enable(core, "photos")
        status, first = read(world, core, query=query)
        assert status == HTTPStatus.OK
        cursor = first["next_cursor"]
        offsets = [0]
        seen = {row["id"] for row in first["latest"]}
        while cursor:
            status, page = read(world, core, query=query + "&cursor=" + urllib.parse.quote(cursor))
            assert status == HTTPStatus.OK and page["total_in_snapshot"] == 225
            assert not seen.intersection(row["id"] for row in page["latest"])
            seen.update(row["id"] for row in page["latest"])
            offsets.append(page["offset"])
            cursor = page["next_cursor"]
        assert offsets == [0, 100, 200] and len(seen) == 225
        from atlas_core.photo_timeline import _asset

        removed = min(rows, key=lambda row: _asset(row, world.clock())["id"])
        source.records.pop(removed.record_id)
        status, refreshed = read(world, core, query=query)
        assert status == HTTPStatus.OK and refreshed["latest"] == first["latest"]
        assert refreshed["next_cursor"] != first["next_cursor"]
        status, old_page = read(world, core, query=query + "&cursor=" + urllib.parse.quote(first["next_cursor"]))
        assert status == HTTPStatus.CONFLICT and "latest" not in old_page
    finally:
        world.close()


def test_owner_can_find_older_native_matches_and_bad_dates_never_reach_provider(tmp_path):
    class FilteredNativePhotos(Photos):
        def photo_metadata_snapshot(self, filters):
            self.calls += 1
            if filters.get("month") == "2018-02":
                assert filters.get("kind") == "video" and filters.get("favourite") == "true"
                return [
                    record("old-native-private", "2018-02-01T00:00:00Z", kind="video", favourite="yes"),
                    record("wrong-month", "2018-03-01T00:00:00Z", kind="video", favourite="yes"),
                ]
            return [record("recent", "2026-10-12T08:00:00Z")]

        def metadata_snapshot(self):
            raise AssertionError("the signed timeline must not fetch and then truncate the unfiltered adapter")

    world = DomainWorld(tmp_path)
    source = FilteredNativePhotos("photos", [])
    world.sources["photos"] = source
    core = world.build()
    try:
        assert read(world, core, query="?month=2018-02")[0] == HTTPStatus.FORBIDDEN and source.calls == 0
        world.enable(core, "photos")
        assert read(world, core)[1]["latest"][0]["kind"] == "photo"
        status, found = read(world, core, query="?month=2018-02&kind=video&favourite=true")
        assert status == HTTPStatus.OK and found["total_in_snapshot"] == 1
        assert found["months"] == [{"month": "2018-02", "photos": 0, "videos": 1}]
        assert "old-native-private" not in repr(found)
        for month in ("0000-01", "9999-12"):
            assert read(world, core, query=f"?month={month}")[0] == HTTPStatus.BAD_REQUEST
        assert source.calls == 2
    finally:
        world.close()


def test_selected_photo_rechecks_its_exact_old_second_before_recent_match_limit(tmp_path):
    import hashlib

    from atlas_core.macos_sources import _photo_filter, photo_record_id

    world = DomainWorld(tmp_path)
    old = "2001-10-28T00:59:59Z"
    photo = record(photo_record_id("synthetic-original-photo"), "2001-10-28T02:59:59.600000+02:00", favourite="yes")
    item = "p" + hashlib.sha256(photo.record_id.encode()).hexdigest()[:24]

    class BoundedNative(Photos):
        def photo_metadata_snapshot(self, filters):
            self.calls += 1
            _expression, arguments = _photo_filter(world.clock(), filters)
            if filters.get("at") == old:
                assert arguments[-3].isoformat() == "2001-10-28T00:59:59+00:00"
                assert arguments[-2].isoformat() == "2001-10-28T01:00:00+00:00"
                return [photo]
            return [record("recent", "2026-10-12T08:00:00Z")]

    source = BoundedNative("photos", [photo])
    world.sources["photos"] = source
    core = world.build()
    try:
        world.enable(core, "photos")
        assert read(world, core, query=f"?item={item}")[1]["latest"] == []
        query = f"?month=2001-10&kind=photo&favourite=true&item={item}&at={old}"
        status, confirmed = read(world, core, query=query)
        assert status == HTTPStatus.OK
        assert [(row["id"], row["taken_at"]) for row in confirmed["latest"]] == [(item, "2001-10-28T00:59:59+00:00")]
        assert read(world, core, query=f"?item={item}&at=2001-10-28T01:00:00Z")[1]["latest"] == []
        requests = source.calls
        for invalid in (
            f"?at={old}",
            f"?item={item}&month=2001-09&at={old}",
            f"?item={item}&at=2001-02-29T00:59:59Z",
            f"?item={item}&at=9999-12-31T23:59:59Z",
        ):
            assert read(world, core, query=invalid)[0] == HTTPStatus.BAD_REQUEST
        assert source.calls == requests
    finally:
        world.close()


def test_a_capped_photo_snapshot_says_so_in_the_1_1_report_and_an_uncapped_one_does_not(tmp_path):  # PRD-Q09
    from datetime import UTC, datetime

    from atlas_core.contracts import validate
    from atlas_core.photo_timeline import timeline

    now = datetime(2026, 12, 20, 9, tzinfo=UTC)
    capped = timeline([], "photos", now, {}, input_capped=True)
    assert capped["input_capped"] is True
    validate("PhotoTimeline", capped, "1.1")
    assert timeline([], "photos", now, {})["input_capped"] is False


def test_a_native_photo_library_over_the_cap_is_reported_as_capped_not_silently_cut(tmp_path):  # PRD-Q09
    from datetime import UTC, datetime

    from atlas_core.macos_sources import MAX_RECORDS, NativeRecords
    from atlas_core.records import Record

    now = datetime(2026, 12, 20, 9, tzinfo=UTC)

    class Platform:
        def fetch(self, domain, when):
            return [
                Record(
                    f"p{n:06d}",
                    "photos",
                    "2026-12-01T10:00:00+00:00",
                    f"Photo {n}",
                    {"kind": "photo", "taken": "2026-12-01T10:00:00+00:00", "size": "1x1", "favourite": "false"},
                )
                for n in range(MAX_RECORDS + 40)
            ]

    adapter = NativeRecords(Platform(), "photos", lambda: now)
    found = adapter.metadata_snapshot()
    assert len(found) == MAX_RECORDS + 1  # one past the cap: the caller can tell the library is bigger than what it reads
