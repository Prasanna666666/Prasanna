"""PHO-03: the Core serves the photo timeline from the photos folder index (metadata only). Synthetic files only."""

import os
import sys
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path

import pytest
import test_domains
from test_domains import KEY, DomainWorld
from test_photo_timeline import read

from atlas_core.app import Core

JAN, MAR = 1_767_225_600, 1_772_323_200  # 2026-01-01 and 2026-03-01, UTC


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A Core whose photos come from a synthetic photos folder, not from a records adapter."""
    photos = tmp_path / "photos"
    photos.mkdir()
    for name, when in (("beach.jpg", JAN), ("dinner.jpg", MAR), ("clip.mov", MAR + 60), ("notes.txt", MAR)):
        path = photos / name
        path.write_bytes(b"synthetic")
        os.utime(path, (when, when))
    monkeypatch.setattr(test_domains, "Core", lambda config: Core(replace(config, photos=("photos", photos), photos_key=KEY + "p")))
    built = DomainWorld(tmp_path)
    yield built
    built.close()


def indexed(world, core=None):
    core = core or world.build()
    world.enable(core, "photos")
    core.indexes["photos"].request_scan()
    core.indexes["photos"].run()
    return core


def test_the_core_serves_the_timeline_from_the_photos_folder_index(world):
    core = world.build()
    assert "photos" not in core.config.records and read(world, core)[0] == HTTPStatus.FORBIDDEN  # no photos grant yet
    core = indexed(world, core)
    status, timeline = read(world, core)
    assert status == HTTPStatus.OK and timeline["total_in_snapshot"] == 3  # the text file is not a photo
    assert timeline["months"] == [{"month": "2026-03", "photos": 1, "videos": 1}, {"month": "2026-01", "photos": 1, "videos": 0}]
    assert [row["kind"] for row in timeline["latest"]] == ["video", "photo", "photo"]
    assert "beach" not in repr(timeline) and "dinner" not in repr(timeline)  # file names stay in the Core
    status, march = read(world, core, query="?month=2026-03&kind=photo")
    assert status == HTTPStatus.OK and march["total_in_snapshot"] == 1


def test_a_withdrawn_photos_grant_refuses_the_folder_timeline(world):
    core = indexed(world)
    core.designation.withdraw("photos", "withdraw-before-folder-timeline")
    assert read(world, core)[0] == HTTPStatus.FORBIDDEN


def test_without_photos_configured_the_timeline_is_not_found(tmp_path):
    plain = DomainWorld(tmp_path)
    try:
        assert read(plain, plain.build())[0] == HTTPStatus.NOT_FOUND
    finally:
        plain.close()


def test_the_website_page_shows_the_timeline_the_core_serves_from_the_folder(world):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from atlas_timeline_web import timeline_page, timeline_report

    core = indexed(world)

    def fetch(path):
        status, body = read(world, core, query=path.removeprefix("/v1/photos/timeline"))
        return body if status == HTTPStatus.OK else None

    page = timeline_page(timeline_report(fetch)).decode()
    assert "Photos and videos counted: 3." in page and "<td>2026-03</td><td>1</td><td>1</td>" in page
    assert "beach" not in page and "dinner" not in page
