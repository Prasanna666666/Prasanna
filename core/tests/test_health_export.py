"""Owner-picked Apple Health data stays local, bounded, and distinct from estimates."""

from datetime import UTC, date, datetime
from zipfile import ZipFile

import pytest
from test_health_csv import health, medication, send  # noqa: F401

from atlas_core.errors import CoreError
from atlas_core.health_export import load_export

PATH = "/v1/health/import/apple-export"
DAY = date(2026, 10, 12)
NOW = datetime(2026, 12, 1, tzinfo=UTC)
XML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE HealthData [<!ELEMENT HealthData ANY><!ELEMENT Record ANY>]>
<HealthData>
  <Record type="HKQuantityTypeIdentifierBloodGlucose" value="5.25" unit="mmol/L" startDate="2026-10-12 23:30:00 -0200" />
  <Record type="HKQuantityTypeIdentifierRestingHeartRate" value="70" unit="count/min" startDate="2026-10-12 11:30:00 +0200" />
  <Record type="HKQuantityTypeIdentifierBodyMass" value="63.120" unit="kg" startDate="2026-10-11 23:30:00 -0200" />
  <Record type="HKQuantityTypeIdentifierBloodGlucose" value="53" unit="mmol" startDate="2026-10-12 12:30:00 +0200" />
  <Record type="HKQuantityTypeIdentifierStepCount" value="100" unit="count" startDate="2026-10-12 12:30:00 +0200" />
  <Workout workoutActivityType="HKWorkoutActivityTypeWalking" />
  <ActivitySummary dateComponents="2026-10-12" />
  <ExportDate value="2026-11-28 12:30:00 +0200" />
  <Me />
</HealthData>"""


def test_owner_zip_import_is_private_idempotent_and_preserves_source_units(health, tmp_path):  # noqa: F811
    world, core, source, store_path, _ = health
    target = tmp_path / "selected.zip"
    with ZipFile(target, "w") as archive:
        archive.writestr("apple_health_export/export.xml", XML)
        archive.writestr("apple_health_export/export_cda.xml", "Not needed")
    original = target.read_bytes()
    body = {"path": str(target), "first": DAY.isoformat(), "last": DAY.isoformat()}
    assert medication(world, core, PATH, body)[0] == 403
    world.enable(core, "health")
    world.clients.register("paired-phone", world.key.public_key(), owner=False)
    assert medication(world, core, PATH, body, client="paired-phone")[0] == 403
    omissions = {"outside_period": 1, "unsupported": 3, "unreadable": 1}
    assert medication(world, core, PATH, body) == (200, {"imported": 2, "duplicates": 0, "skipped": 5, "omitted": omissions})
    assert medication(world, core, PATH, body) == (200, {"imported": 0, "duplicates": 2, "skipped": 5, "omitted": omissions})
    assert target.read_bytes() == original
    assert b"Apple Health export" not in store_path.read_bytes()
    glucose = next(row for row in source.records.values() if row.title == "Blood glucose")
    assert glucose.fields["value"] == "5.25" and glucose.fields["unit"] == "mmol/L"
    assert glucose.date.startswith("2026-10-13T01:30") and "basis" not in glucose.fields
    status, summary = send(world, core, "/v1/health/summary")
    assert status == 200
    assert all(row["latest"]["basis"] == "unlabelled" and row["latest"]["source"] == "apple_health_export" for row in summary["measures"])


@pytest.mark.parametrize(
    "content",
    [
        XML.replace("</HealthData>", ""),
        '<!DOCTYPE HealthData [<!ENTITY hidden "test">]><HealthData>&hidden;</HealthData>',
        '<!DOCTYPE HealthData SYSTEM "urn:local:example"><HealthData/>',
        "<unknown/>",
    ],
)
def test_disallowed_or_malformed_xml_never_saves_a_partial_import(health, tmp_path, content):  # noqa: F811
    world, core, source, _, _ = health
    world.enable(core, "health")
    target = tmp_path / "selected.xml"
    target.write_text(content)
    body = {"path": str(target), "first": DAY.isoformat(), "last": DAY.isoformat()}
    assert medication(world, core, PATH, body)[0] == 400
    assert source.records == {}


def test_no_follow_and_live_consent(tmp_path):
    target = tmp_path / "selected.xml"
    target.write_text(XML)
    checks = iter([True, False])
    with pytest.raises(CoreError, match="source_denied"):
        load_export(target, DAY, DAY, NOW, lambda: next(checks))
    link = tmp_path / "link.xml"
    link.symlink_to(target)
    with pytest.raises(CoreError, match="invalid_request"):
        load_export(link, DAY, DAY, NOW, lambda: True)


def test_same_unit_trend_has_exact_endpoints_and_declines_ambiguous_dates(health):  # noqa: F811
    world, core, _, _, _ = health
    world.enable(core, "health")
    header = "observed_at,measure,unit,value,basis\n"
    observations = (
        "2026-10-10T09:00:00+00:00,Body weight,kg,63.14,estimated\n"
        "2026-10-12T08:00:00+00:00,Body weight,kg,62.83,measured\n"
        "2026-10-12T08:00:00+00:00,Body weight,lb,137.05,measured\n"
    )
    assert send(world, core, "/v1/health/import-csv", header + observations)[0] == 200
    status, result = send(world, core, "/v1/health/summary")
    assert status == 200
    by_unit = {row["unit"]: row for row in result["measures"]}
    assert by_unit["kg"]["trend"] == {
        "state": "recorded_change",
        "first": {"date": "2026-10-10", "value": "63.14", "basis": "estimated", "source": "owner_csv"},
        "change": "-0.31",
    }
    assert by_unit["lb"]["trend"] == {"state": "insufficient_dates"}
    assert send(world, core, "/v1/health/import-csv", header + "2026-10-12T15:00:00+00:00,Body weight,kg,63.17,estimated\n")[0] == 200
    measures = send(world, core, "/v1/health/summary")[1]["measures"]
    assert next(row for row in measures if row["unit"] == "kg")["trend"] == {"state": "ambiguous"}


@pytest.mark.parametrize("extension", ["xml", "zip"])
@pytest.mark.parametrize("change", ["different_inode", "same_inode", "removed", "permission_withdrawn"])
def test_import_never_commits_after_the_selected_file_or_permission_changes(health, tmp_path, monkeypatch, extension, change):  # noqa: F811
    import os

    from atlas_core import health_export

    world, core, source, _, _ = health
    world.enable(core, "health")
    target = tmp_path / f"selected.{extension}"
    alternate = tmp_path / f"replacement.{extension}"

    def write(path, content):
        if extension == "xml":
            path.write_text(content)
        else:
            with ZipFile(path, "w") as archive:
                archive.writestr("apple_health_export/export.xml", content)

    write(target, XML)
    before = target.stat()
    original_parse = health_export._parse

    def change_after_decoding(*args):
        found = original_parse(*args)
        if change == "different_inode":
            write(alternate, XML.replace("5.25", "6.25"))
            os.utime(alternate, ns=(before.st_atime_ns, before.st_mtime_ns))
            alternate.replace(target)
        elif change == "same_inode":
            write(target, XML.replace("5.25", "6.25"))
            os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        elif change == "removed":
            target.unlink()
        else:
            core.designation.withdraw("health", "fixture-health-withdrawal")
        return found

    monkeypatch.setattr(health_export, "_parse", change_after_decoding)
    body = {"path": str(target), "first": DAY.isoformat(), "last": DAY.isoformat()}
    status, result = medication(world, core, PATH, body)
    assert status == (403 if change == "permission_withdrawn" else 409)
    assert result["code"] == ("source_denied" if change == "permission_withdrawn" else "conflict")
    assert source.records == {} and "5.25" not in str(result) and str(target) not in str(result)
