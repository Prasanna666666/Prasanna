"""The photos index: metadata rows from a synthetic folder, in an encrypted store, with purge and a grant check. Synthetic files only."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kit" / "src"))

from atlas_core.photo_index import PhotoIndex

KEY = "k" * 64


class Access:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def permitted(self, source_type):
        return self.allowed


def make(folder: Path, name: str, when: float) -> None:
    path = folder / name
    path.write_bytes(b"synthetic")
    os.utime(path, (when, when))


@pytest.fixture
def folder(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make(photos, "a.jpg", 1_700_000_000)
    make(photos, "b.mov", 1_700_000_100)
    make(photos, "notes.txt", 1_700_000_200)
    return photos


def index(tmp_path, folder, access=None):
    return PhotoIndex(tmp_path / "photos.db", KEY, folder, "photos", access=access or Access())


def test_a_run_builds_one_row_per_photo_or_video(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    report = idx.coverage()
    assert report["total"] == 2 and report["searched"] == 2 and report["scan_complete"] is True
    assert report["complete"] is True and report["pending"] == 0 and report["paused"] is None
    assert report["newest_ts"] == 1_700_000_100.0
    idx.close()


def test_a_removed_file_leaves_the_index_on_the_next_run(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    (folder / "b.mov").unlink()
    idx.request_scan()
    idx.run()
    assert idx.coverage()["total"] == 1
    idx.close()


def test_a_point_lookup_returns_a_version_and_unknown_ids_return_none(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    ids = [r[0] for r in idx._conn.execute("SELECT id FROM photos")]
    assert idx.get(ids[0]).version_sha256 and idx.get("missing") is None
    idx.close()


def test_without_a_current_grant_nothing_is_read(tmp_path, folder):
    idx = index(tmp_path, folder, Access(allowed=False))
    assert idx.run() == {}
    assert idx.coverage()["total"] == 0
    idx.close()


def test_a_word_no_photo_has_finds_nothing_and_watching_is_not_part_of_this_index(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()  # PHO-02: photo search now answers from file names; a word that matches no photo still returns nothing
    assert idx.search("photos", "zzz-no-such-photo") == [] and idx.fingerprints() is None
    idx.close()


def test_a_paused_index_says_so(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.pause_growth("disk_pressure")
    assert idx.coverage()["paused"] == "disk_pressure"
    idx.close()


def test_purge_removes_everything_derived_from_the_folder(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    idx.purge()
    report = idx.coverage()
    assert report["total"] == 0 and report["scan_complete"] is False
    idx.close()


def test_the_store_is_encrypted_on_disk(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    idx.close()
    assert b"CREATE TABLE" not in (tmp_path / "photos.db").read_bytes()


def test_an_unchanged_folder_writes_nothing_on_the_next_run(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    assert idx.run() == {}  # within the interval
    idx.request_scan()
    assert idx.run() == {"indexed": 0, "removed": 0}  # a forced scan finds nothing changed
    make(folder, "c.png", 1_700_000_300)
    idx.request_scan()
    assert idx.run() == {"indexed": 1, "removed": 0}
    idx.close()


def test_a_changed_file_is_rewritten_and_its_old_row_replaced(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    make(folder, "a.jpg", 1_700_005_000)
    idx.request_scan()
    assert idx.run() == {"indexed": 1, "removed": 0}
    assert idx.coverage()["total"] == 2
    idx.close()


def test_the_folder_is_not_walked_again_within_the_interval(tmp_path, folder, monkeypatch):

    idx = index(tmp_path, folder)
    idx.run()
    make(folder, "c.png", 1_700_000_300)
    assert idx.run() == {}  # within the interval: not walked
    idx.request_scan()
    assert idx.run() == {"indexed": 1, "removed": 0}  # an explicit request walks it at once
    idx.close()


class RevokedDuringRead:
    """The grant is current when the run starts, and revoked before the run writes anything."""

    def __init__(self):
        self.calls = 0

    def permitted(self, source_type):
        self.calls += 1
        return self.calls == 1


def test_a_revocation_during_the_folder_read_leaves_no_derived_rows(tmp_path, folder):
    idx = PhotoIndex(tmp_path / "photos.db", KEY, folder, "photos", access=RevokedDuringRead())
    assert idx.run() == {}
    assert idx.coverage()["total"] == 0
    idx.close()


def test_purge_after_a_revoked_run_keeps_the_index_empty(tmp_path, folder):
    access = Access()
    idx = index(tmp_path, folder, access)
    idx.run()
    access.allowed = False
    idx.purge()
    idx.request_scan()
    assert idx.run() == {}  # a later run does not repopulate it
    assert idx.coverage()["total"] == 0
    idx.close()


def _photo_id(folder: Path, name: str) -> str:
    from atlas_core.photo_folder import read_entries

    return next(e.record.record_id for e in read_entries(folder) if e.relative == name)


def _jpeg_with_camera(path: Path, make: str) -> None:
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F] = make  # Make, a base-IFD EXIF tag
    Image.new("RGB", (4, 3), "white").save(path, format="JPEG", exif=exif)


def test_the_details_hold_the_file_facts_and_the_exif_tags(tmp_path, folder):
    _jpeg_with_camera(folder / "camera.jpg", "Synthetic Camera")
    idx = index(tmp_path, folder)
    idx.run()
    idx.request_scan()
    idx.run()
    details = idx.details(_photo_id(folder, "camera.jpg"))
    assert details["file_name"] == "camera.jpg"
    assert details["extension"] == ".jpg"
    assert details["width"] == "4" and details["height"] == "3"
    assert details["image_format"] == "JPEG"
    assert details["tiff_make"] == "Synthetic Camera"
    assert int(details["size_bytes"]) > 0 and "modified" in details
    video = idx.details(_photo_id(folder, "b.mov"))
    assert video["file_name"] == "b.mov" and "width" not in video  # videos: file facts only
    idx.close()


def test_an_unchanged_photo_is_not_read_again_and_a_changed_one_is(tmp_path, folder, monkeypatch):
    import atlas_core.photo_index as module

    _jpeg_with_camera(folder / "camera.jpg", "First")
    reads = []
    real = module.file_details
    monkeypatch.setattr(module, "file_details", lambda *a: reads.append(a[2]) or real(*a))
    idx = index(tmp_path, folder)
    idx.run()
    assert sorted(reads) == ["a.jpg", "b.mov", "camera.jpg"]
    reads.clear()
    idx.request_scan()
    idx.run()
    assert reads == []  # same size and modified time: nothing is read again
    _jpeg_with_camera(folder / "camera.jpg", "Second camera, now with a longer name")
    idx.request_scan()
    idx.run()
    assert reads == ["camera.jpg"]  # the changed file is read again
    assert idx.details(_photo_id(folder, "camera.jpg"))["tiff_make"].startswith("Second camera")
    idx.close()


def test_an_index_made_before_details_is_upgraded_and_refilled(tmp_path, folder):
    from kit.db import connect

    old = connect(tmp_path / "photos.db", KEY)
    old.executescript("CREATE TABLE photos (id TEXT PRIMARY KEY, kind TEXT NOT NULL, taken TEXT NOT NULL, version TEXT NOT NULL, epoch REAL NOT NULL);")
    old.execute("INSERT INTO photos VALUES ('old', 'photo', '2023-11-14T22:13:20+00:00', 'v', 1700000000.0)")
    old.commit()
    old.close()
    idx = index(tmp_path, folder)
    assert idx.details("old") == {}  # the upgraded old row has no details yet
    idx.run()
    idx.request_scan()
    idx.run()
    assert idx.details(_photo_id(folder, "a.jpg"))["file_name"] == "a.jpg"
    assert idx.coverage()["total"] == 2  # two photos in the folder; the old row for a file that is not there is removed
    idx.close()


def _camera_photo(folder: Path, name: str, lat: float | None, lon: float | None, capture: str | None) -> None:
    from PIL import Image

    exif = Image.Exif()
    if capture:
        exif[0x0132] = capture  # DateTime
        exif.get_ifd(0x8769)[0x9003] = capture  # DateTimeOriginal, in the Exif block
    if lat is not None and lon is not None:
        gps = exif.get_ifd(0x8825)
        gps.update({1: "N" if lat >= 0 else "S", 2: (abs(lat), 0.0, 0.0), 3: "E" if lon >= 0 else "W", 4: (abs(lon), 0.0, 0.0)})
        exif[0x8825] = gps
    Image.new("RGB", (4, 3), "white").save(folder / name, format="JPEG", exif=exif)


def test_photos_can_be_found_by_time_size_and_place(tmp_path, folder):
    _camera_photo(folder, "paris.jpg", 48.8566, 2.3522, "2023:06:01 10:00:00")
    _camera_photo(folder, "sydney.jpg", -33.8688, 151.2093, "2024:02:14 18:30:00")
    idx = index(tmp_path, folder)
    idx.run()
    idx.request_scan()
    idx.run()
    names = lambda hits: [h["file_name"] for h in hits]  # noqa: E731
    assert names(idx.find(near=(48.85, 2.35, 50))) == ["paris.jpg"]  # within 50 km of Paris
    assert names(idx.find(near=(-33.87, 151.2, 50))) == ["sydney.jpg"]
    assert names(idx.find(since="2024-01-01T00:00:00")) == ["sydney.jpg"]  # the two fixture files are dated 2023
    assert names(idx.find(since="2023-06-01T00:00:00", until="2023-06-30T23:59:59")) == ["paris.jpg"]  # EXIF capture time is used
    assert all(h["size_bytes"] > 0 for h in idx.find(kind="photo"))
    assert names(idx.find(kind="video")) == ["b.mov"]
    assert idx.find(min_bytes=10**9) == []  # no photo is that large
    idx.close()
