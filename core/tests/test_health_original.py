"""UC-018 / SCR-03: opening the original of an imported Health reading, through the signed Core route.

Each reading keeps a locator from its import (the file, the Record element's index and a digest of its attributes). The original opens only while the
file and the element still match what was imported. A changed file, a missing file, a reading without a locator and a withdrawn grant each get an
explicit state, and nothing from the file is shown in those cases. Re-importing keeps every record id and the first locator. Synthetic data only."""

from __future__ import annotations

import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from zipfile import ZipFile

import pytest
from defusedxml import ElementTree
from test_health_csv import CLIENT, health, medication, send  # noqa: F401

from atlas_core.health_export import _row_digest
from atlas_core.records import Record

PATH = "/v1/health/import/apple-export"
ORIGINAL = "/v1/health/original"
DAY = date(2026, 10, 12)
NOW = datetime(2026, 12, 1, tzinfo=UTC)
GLUCOSE = '<Record type="HKQuantityTypeIdentifierBloodGlucose" value="5.25" unit="mmol/L" startDate="2026-10-12 23:30:00 -0200" />'
PULSE = '<Record type="HKQuantityTypeIdentifierRestingHeartRate" value="70" unit="count/min" startDate="2026-10-12 11:30:00 +0200" />'
XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<HealthData>
  <Me />
  {PULSE}
  <Workout workoutActivityType="HKWorkoutActivityTypeWalking" />
  {GLUCOSE}
  <ExportDate value="2026-11-28 12:30:00 +0200" />
</HealthData>"""
SHOWN = {"value": "5.25", "unit": "mmol/L", "startDate": "2026-10-12 23:30:00 -0200"}


def _import(world, core, path, *, first=DAY):
    body = {"path": str(path), "first": first.isoformat(), "last": first.isoformat()}
    return medication(world, core, PATH, body)


def _reading_id(source, title):
    return next(row.record_id for row in source.records.values() if row.title == title)


def _original(world, core, record_id, client=CLIENT):
    return medication(world, core, ORIGINAL, {"record_id": record_id}, client=client)


def _identity_of(path):
    """The content identity of the glucose row in a file that was imported once."""
    row = {**SHOWN, "type": "HKQuantityTypeIdentifierBloodGlucose"}
    element = next(found for found in ElementTree.parse(io.StringIO(XML)).getroot() if found.get("type") == row["type"])
    digest = hashlib.sha256(json.dumps(sorted(element.attrib.items()), ensure_ascii=False).encode()).hexdigest()
    return {"file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "row_sha256": digest, "other_files": 0}


@pytest.fixture
def imported(health, tmp_path):  # noqa: F811
    world, core, source, _store_path, _store_key = health
    target = tmp_path / "export.xml"
    target.write_text(XML, encoding="utf-8")
    world.enable(core, "health")
    status, result = _import(world, core, target)
    assert (status, result["imported"]) == (200, 2)
    return world, core, source, target


def test_an_imported_reading_opens_its_own_row_of_the_unchanged_file_end_to_end(imported):
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    assert _original(world, core, record_id) == (
        200,
        {"state": "ready", "file": "export.xml", "row": 2, "attributes": SHOWN, "duplicates": 0, **_identity_of(target)},
    )
    status, result = _original(world, core, record_id)
    assert status == 200 and "startDate" in result["attributes"] and "sourceName" not in result["attributes"]
    assert str(target) not in json.dumps(result)  # the stored path is never shown


def test_a_changed_source_file_does_not_open_as_if_it_were_unchanged(imported):
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    target.write_text(XML.replace("5.25", "5.26"), encoding="utf-8")
    status, result = _original(world, core, record_id)
    assert (status, result) == (200, {"state": "changed"})
    assert "attributes" not in result and "5.26" not in json.dumps(result)


def test_a_source_file_that_changes_only_outside_the_reading_is_still_changed(imported):
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    target.write_text(XML.replace("<Me />", "<Me />\n  <!-- added later -->"), encoding="utf-8")
    assert _original(world, core, record_id) == (200, {"state": "changed"})


def test_a_removed_source_file_is_named_as_missing(imported):
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    target.unlink()
    assert _original(world, core, record_id) == (200, {"state": "unavailable", "reason": "file_missing"})


def test_a_withdrawn_health_grant_withholds_the_original_before_anything_is_read(imported):
    world, core, source, _target = imported
    record_id = _reading_id(source, "Blood glucose")
    core.designation.withdraw("health", "withdraw-before-original")
    status, result = _original(world, core, record_id)
    assert (status, result) == (200, {"state": "denied"})
    assert "attributes" not in result and "5.25" not in json.dumps(result)


def test_a_grant_withdrawn_during_the_read_shows_no_original(imported, monkeypatch):
    world, core, source, _target = imported
    record_id = _reading_id(source, "Blood glucose")
    from atlas_core import health_export

    real = health_export._row_at

    def read_then_withdraw(handle, index, permitted):
        found = real(handle, index, permitted)
        core.designation.withdraw("health", "withdraw-during-original")
        return found

    monkeypatch.setattr(health_export, "_row_at", read_then_withdraw)
    status, result = _original(world, core, record_id)
    assert (status, result) == (200, {"state": "denied"})


def test_the_original_is_for_the_owner_under_the_health_grant_only(imported):
    world, core, source, _target = imported
    record_id = _reading_id(source, "Blood glucose")
    assert _original(world, core, record_id, client="unknown-client-0001")[0] == 401  # an unregistered client is not signed in
    world.clients.register("paired-phone", world.key.public_key(), owner=False)
    assert _original(world, core, record_id, client="paired-phone")[0] == 403  # a paired, non-owner device is refused
    assert _original(world, core, "not/an/id")[0] == 400
    assert _original(world, core, record_id)[0] == 200


def test_reimporting_the_same_export_keeps_every_record_id_and_its_first_locator(imported):
    world, core, source, target = imported
    before = {row.record_id: row for row in source.records.values()}
    assert _import(world, core, target) == (
        200,
        {"imported": 0, "duplicates": 2, "skipped": 1, "omitted": {"outside_period": 0, "unsupported": 1, "unreadable": 0}},
    )
    assert set(source.records) == set(before)
    record_id = _reading_id(source, "Blood glucose")
    assert _original(world, core, record_id)[1]["state"] == "ready"


def test_reimporting_a_changed_file_keeps_the_old_locator_and_the_new_value_gets_its_own(imported):
    world, core, source, target = imported
    old_id = _reading_id(source, "Blood glucose")
    target.write_text(XML.replace("5.25", "5.26"), encoding="utf-8")
    status, result = _import(world, core, target)
    assert status == 200 and result["imported"] == 1  # the value is part of the record id, so the corrected value is a new record
    new_id = next(row.record_id for row in source.records.values() if row.fields["value"] == "5.26")
    assert old_id != new_id and old_id in source.records
    assert _original(world, core, old_id)[1] == {"state": "changed"}
    assert _original(world, core, new_id)[1]["state"] == "ready"


def test_a_zip_export_opens_the_member_it_came_from(health, tmp_path):  # noqa: F811
    world, core, source, _path, _key = health
    target = tmp_path / "selected.zip"
    with ZipFile(target, "w") as archive:
        archive.writestr("apple_health_export/export.xml", XML)
    world.enable(core, "health")
    assert _import(world, core, target)[1]["imported"] == 2
    record_id = _reading_id(source, "Blood glucose")
    assert _original(world, core, record_id) == (
        200,
        {"state": "ready", "file": "selected.zip", "row": 2, "attributes": SHOWN, "duplicates": 0, **_identity_of(target)},
    )
    target.write_bytes(target.read_bytes()[:-1] + b"x")
    assert _original(world, core, record_id) == (200, {"state": "changed"})


def test_a_reading_imported_before_locators_were_kept_says_so_and_opens_nothing(health):  # noqa: F811
    world, core, source, _path, _key = health
    old = Record(
        "apple-legacy-0001",
        "health",
        "2026-10-12T21:30:00+00:00",
        "Blood glucose",
        {"measure": "Blood glucose", "unit": "mmol/L", "value": "5.25", "source": "Apple Health export"},
    )
    assert source.import_owner_health([old], lambda commit: (commit(), True)[1]) == 1
    world.enable(core, "health")
    assert _original(world, core, "apple-legacy-0001") == (200, {"state": "unavailable", "reason": "not_recorded"})


def test_a_csv_reading_says_its_text_is_not_kept_and_an_entry_has_no_file(health):  # noqa: F811
    world, core, source, _path, _key = health
    world.enable(core, "health")
    csv_text = "observed_at,measure,unit,value,basis\n2026-10-12T08:00:00Z,Body weight,kg,72.5,measured\n"
    status, result = send(world, core, "/v1/health/import-csv", csv_text)
    assert status == 201 and result["imported"] == 1
    csv_id = next(row.record_id for row in source.records.values() if row.fields.get("source") == "Owner CSV")
    assert _original(world, core, csv_id) == (200, {"state": "unavailable", "reason": "csv_not_kept"})
    entry = {"id": "reading-typed-0001", "observed_at": "2026-10-12T08:00:00Z", "measure": "Body weight", "unit": "kg", "value": "72.5", "basis": "measured"}
    assert medication(world, core, "/v1/health/readings", entry)[0] == 201
    assert _original(world, core, "reading-typed-0001") == (200, {"state": "unavailable", "reason": "no_source_file"})
    assert _original(world, core, "reading-that-is-not-there")[1] == {"state": "unavailable", "reason": "not_found"}


def test_a_row_digest_is_the_same_for_the_same_attributes_only():
    assert _row_digest({"a": "1", "b": "2"}) == _row_digest({"b": "2", "a": "1"})
    assert _row_digest({"a": "1"}) != _row_digest({"a": "2"})


def test_a_reading_repeated_in_other_rows_opens_the_first_row_and_says_how_many_more(health, tmp_path):  # noqa: F811
    """UC-018 (R101): equal readings from different rows share one record id. The original shown is the first row, and the page says the
    same reading appears in other rows, so the owner is never shown one copy as if it were the only one."""
    world, core, source, _store_path, _store_key = health
    repeated = f"{GLUCOSE}\n  {GLUCOSE}\n  {GLUCOSE}"
    target = tmp_path / "export.xml"
    target.write_text(XML.replace(GLUCOSE, repeated), encoding="utf-8")
    world.enable(core, "health")
    status, result = _import(world, core, target)
    assert status == 200 and result["imported"] == 2  # three equal rows are one reading, imported once
    record_id = _reading_id(source, "Blood glucose")

    status, original = _original(world, core, record_id)

    assert status == 200 and original["state"] == "ready" and original["row"] == 2
    assert original["duplicates"] == 2 and original["attributes"] == SHOWN


GLUCOSE_OTHER = (
    '<Record type="HKQuantityTypeIdentifierBloodGlucose" value="5.25" unit="mmol/L" startDate="2026-10-13 01:30:00 +0000" sourceName="Other meter" />'
)


def test_equal_observations_with_different_source_attributes_are_one_reading_and_open_the_first_row(health, tmp_path):  # noqa: F811
    """UC-018 (R102): the same instant and value written with another offset and another source name is one reading. The original shown is
    the first row exactly as the file holds it, and the other row is counted, not shown."""
    world, core, source, _store_path, _store_key = health
    target = tmp_path / "export.xml"
    target.write_text(XML.replace(GLUCOSE, f"{GLUCOSE}\n  {GLUCOSE_OTHER}"), encoding="utf-8")
    world.enable(core, "health")
    status, result = medication(world, core, PATH, {"path": str(target), "first": DAY.isoformat(), "last": "2026-10-13"})
    assert (status, result["imported"]) == (200, 2)  # the pulse and one glucose reading
    record_id = _reading_id(source, "Blood glucose")

    status, original = _original(world, core, record_id)

    assert status == 200 and original["state"] == "ready" and original["row"] == 2 and original["duplicates"] == 1
    assert original["attributes"] == SHOWN and "Other meter" not in json.dumps(original)


def test_a_locator_kept_before_repeats_were_counted_reports_no_count_rather_than_zero(tmp_path):
    """UC-018 (R102): a locator stored before the count existed has no duplicates field. The response then omits it, so the count is unknown."""
    import hashlib

    from atlas_core import health_export as export

    target = tmp_path / "export.xml"
    target.write_text(XML, encoding="utf-8")
    origin = {"kind": "apple_health_export", "member": None, "row": 1, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "digest": ""}
    with open(target, "rb") as handle:
        origin["digest"] = _row_digest(export._imported_row(handle, origin, lambda: True))

    class Store:
        def owner_record_origin(self, record_id):
            return True, json.dumps({**origin, "path": str(target)}), "Apple Health export"

    result = export.health_original(Store(), "apple-legacy", lambda: True)

    assert result["state"] == "ready" and result["attributes"] == SHOWN
    assert "duplicates" not in result


def test_a_file_replaced_by_rename_after_it_was_checked_still_shows_only_the_checked_version(imported, monkeypatch):
    """Concurrent replacement: the file is checked on the handle that is read, so a rename after the check cannot mix two versions."""
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    from atlas_core import health_export

    real = health_export._row_at

    def read_after_rename(handle, index, permitted):
        replacement = target.with_name("replacement.xml")
        replacement.write_text(XML.replace("5.25", "5.26"), encoding="utf-8")
        replacement.replace(target)  # new inode under the same path; the open handle still holds the checked file
        return real(handle, index, permitted)

    monkeypatch.setattr(health_export, "_row_at", read_after_rename)
    status, result = _original(world, core, record_id)
    assert status == 200
    identity = {key: result.pop(key) for key in ("file_sha256", "row_sha256", "other_files")}
    assert identity["file_sha256"] == hashlib.sha256(XML.encode()).hexdigest() and identity["other_files"] == 0
    assert result == {"state": "ready", "file": "export.xml", "row": 2, "attributes": SHOWN, "duplicates": 0}
    assert "5.26" not in json.dumps(result)


def test_a_file_rewritten_in_place_after_it_was_checked_is_changed_and_nothing_is_shown(imported, monkeypatch):
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    from atlas_core import health_export

    real = health_export._row_at

    def read_after_in_place_write(handle, index, permitted):
        target.write_text(XML.replace("5.25", "5.26"), encoding="utf-8")  # same inode, rewritten under the open handle
        return real(handle, index, permitted)

    monkeypatch.setattr(health_export, "_row_at", read_after_in_place_write)
    status, result = _original(world, core, record_id)
    assert (status, result) == (200, {"state": "changed"})
    assert "5.26" not in json.dumps(result) and "attributes" not in result


def test_the_identity_names_the_file_and_row_and_counts_other_files_that_carried_the_reading(imported, tmp_path):
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    _, first = _original(world, core, record_id)
    assert first["file_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest() and len(first["row_sha256"]) == 64 and first["other_files"] == 0
    second = tmp_path / "later-export.xml"
    second.write_text(XML.replace("12:30:00", "13:30:00"), encoding="utf-8")  # another export that carries the same readings
    for _ in range(2):  # importing the same other file again is not another source
        assert _import(world, core, second)[1]["imported"] == 0
    _, later = _original(world, core, record_id)
    assert later == {**first, "other_files": 1}


def test_concurrent_reads_of_one_original_each_see_the_checked_file_or_say_it_changed(imported):
    _world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    expected = core.service.health_original(record_id)
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(lambda _n: core.service.health_original(record_id), range(32))) == [expected] * 32
    replacement = target.with_name("replacement.xml")
    replacement.write_text(XML.replace("5.25", "5.26"), encoding="utf-8")
    with ThreadPoolExecutor(8) as pool:
        replies = [pool.submit(core.service.health_original, record_id) for _ in range(16)]
        replacement.replace(target)
        results = [reply.result() for reply in replies]
    assert all(result == expected or result == {"state": "changed"} for result in results)
    assert "5.26" not in json.dumps(results)


def test_a_file_changed_outside_the_reading_after_its_row_was_read_is_changed_and_nothing_is_shown(imported, monkeypatch):
    """SCR-03 (b): a write after the row was read, outside that row, still means the file that was read is no longer the file on disk. The
    identity is re-checked after the read, so the reply never names the checked file's hash for a file that has since changed."""
    world, core, source, target = imported
    record_id = _reading_id(source, "Blood glucose")
    from atlas_core import health_export

    real = health_export._row_at

    def read_then_change_elsewhere(handle, index, permitted):
        found = real(handle, index, permitted)
        target.write_text(XML.replace("<Me />", "<Me />\n  <!-- added later -->"), encoding="utf-8")  # same inode, rewritten after the read
        return found

    monkeypatch.setattr(health_export, "_row_at", read_then_change_elsewhere)
    status, result = _original(world, core, record_id)
    assert (status, result) == (200, {"state": "changed"})
    assert "attributes" not in result and "file_sha256" not in result
