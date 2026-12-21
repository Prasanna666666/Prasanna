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


def test_search_and_watching_are_not_part_of_this_index(tmp_path, folder):
    idx = index(tmp_path, folder)
    idx.run()
    assert idx.search("photos", "a") == [] and idx.fingerprints() is None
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
