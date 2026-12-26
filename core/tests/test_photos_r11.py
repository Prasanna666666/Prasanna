"""PHO-01 (photo list with the date source of each photo) and PHO-02 (date provenance: the EXIF capture date, the file's modified time
labelled as such, and unknown dates marked unknown, never guessed). Synthetic files and metadata only, no real photos."""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from atlas_timeline_web import timeline_page  # noqa: E402
from PIL import Image  # noqa: E402

from atlas_core.photo_folder import read_folder  # noqa: E402
from atlas_core.photo_timeline import timeline  # noqa: E402
from atlas_core.records import Record  # noqa: E402

NOW = datetime(2026, 12, 1, tzinfo=UTC)
FILE_TIME = 1_700_000_000  # the file's modified time: 2023-11-14, deliberately not the capture date below


def jpeg_with_capture_date(folder: Path, name: str, capture: str | None) -> Path:
    """A synthetic JPEG. With `capture` ("YYYY:MM:DD HH:MM:SS") it carries EXIF DateTimeOriginal; otherwise no EXIF date."""
    path = folder / name
    image = Image.new("RGB", (8, 8), (10, 20, 30))
    if capture is None:
        image.save(path, "JPEG")
    else:
        exif = Image.Exif()
        exif.get_ifd(0x8769)[0x9003] = capture  # DateTimeOriginal in the Exif block
        image.save(path, "JPEG", exif=exif)
    os.utime(path, (FILE_TIME, FILE_TIME))
    return path


def by_name(records: list[Record], name: str) -> Record:
    return next(r for r in records if r.title == name)


def test_exif_capture_date_is_the_date_taken_not_the_file_time(tmp_path):  # PHO-02
    jpeg_with_capture_date(tmp_path, "holiday.jpg", "2020:05:06 07:08:09")
    record = by_name(read_folder(tmp_path), "holiday.jpg")
    assert record.fields["taken"].startswith("2020-05-06T07:08:09")


def test_the_record_says_which_source_gave_its_date(tmp_path):  # PHO-02; BLOCKED: records/policy-rules.json has no date_source field
    jpeg_with_capture_date(tmp_path, "holiday.jpg", "2020:05:06 07:08:09")
    jpeg_with_capture_date(tmp_path, "scan.jpg", None)
    records = read_folder(tmp_path)
    assert by_name(records, "holiday.jpg").fields["date_source"] == "exif"
    assert by_name(records, "scan.jpg").fields["date_source"] == "file_modified"


def test_a_photo_without_a_capture_date_uses_the_file_time(tmp_path):  # PHO-02
    jpeg_with_capture_date(tmp_path, "scan.jpg", None)
    assert by_name(read_folder(tmp_path), "scan.jpg").fields["taken"].startswith("2023-11-14T")


def test_an_unreadable_date_is_unknown_and_is_not_placed_in_a_month(tmp_path):  # PHO-02
    good = Record("ph1", "photos", "2026-03-01T00:00:00+00:00", "a.jpg", {"kind": "photo", "taken": "2026-03-01T00:00:00+00:00"})
    bad = Record("ph2", "photos", "", "b.jpg", {"kind": "photo", "taken": "not a date"})
    future = Record("ph3", "photos", "2999-01-01T00:00:00+00:00", "c.jpg", {"kind": "photo", "taken": "2999-01-01T00:00:00+00:00"})
    report = timeline([good, bad, future], "photos", NOW, {})  # a future date is left out, as before (test_photo_timeline)
    unknown = [row for row in report["latest"] if row.get("date_source") == "unknown"]
    assert len(unknown) == 1 and unknown[0]["taken_at"] is None and report["total_in_snapshot"] == 2
    assert [row["month"] for row in report["months"]] == ["2026-03", "unknown"]
    assert report["months"][-1]["photos"] == 1
    assert report["latest"][0]["taken_at"].startswith("2026-03-01")


def test_each_listed_photo_shows_its_date_source_on_the_website():  # PHO-01
    report = {
        "state": "metadata_snapshot",
        "total_in_snapshot": 3,
        "input_capped": False,
        "latest": [
            {"id": "p" + "a" * 24, "taken_at": "2026-03-01T00:02:00+00:00", "kind": "photo", "size": None, "favourite": False, "date_source": "exif"},
            {"id": "p" + "b" * 24, "taken_at": "2026-03-01T00:01:00+00:00", "kind": "photo", "size": None, "favourite": False, "date_source": "file_modified"},
            {"id": "p" + "c" * 24, "taken_at": None, "kind": "video", "size": None, "favourite": False, "date_source": "unknown"},
        ],
        "months": [{"month": "2026-03", "photos": 2, "videos": 0}, {"month": "unknown", "photos": 0, "videos": 1}],
    }
    page = timeline_page(report).decode()
    assert "2026-03-01T00:02:00+00:00: photo; date from the capture time in the photo</li>" in page
    assert "2026-03-01T00:01:00+00:00: photo; date is the file's modified time, not a capture date</li>" in page
    assert "video; date unknown</li>" in page


def test_every_photo_the_core_returns_is_listed_newest_first_not_just_twenty(tmp_path):  # PHO-01
    latest = [
        {"id": "p" + format(n, "024x"), "taken_at": f"2026-01-{n:02d}T00:00:00+00:00", "kind": "photo", "size": None, "favourite": False, "date_source": "exif"}
        for n in range(30, 0, -1)  # the Core sends newest first; the page keeps that order
    ]
    report = {
        "state": "metadata_snapshot",
        "total_in_snapshot": 30,
        "input_capped": False,
        "latest": latest,
        "months": [{"month": "2026-01", "photos": 30, "videos": 0}],
    }
    page = timeline_page(report).decode()
    assert "2026-01-30T00:00:00+00:00" in page and "2026-01-01T00:00:00+00:00" in page
    assert page.index("2026-01-30T00:00:00+00:00") < page.index("2026-01-01T00:00:00+00:00")
