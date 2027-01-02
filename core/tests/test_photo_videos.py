"""PHO-01: videos in the photo folder are shown on the Photos page, newest first, and played over byte ranges. Synthetic files only."""

from __future__ import annotations

import builtins
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_cache_box
import atlas_photos as ap
import atlas_web
from test_photo_manager import save, scene
from test_workspaces_web import Web

CLIP = bytes(range(256)) * 1000  # 256,000 synthetic bytes, more than one chunk


@pytest.fixture(autouse=True)
def sealed_cache():
    atlas_cache_box.activate(bytes(range(32)))
    ap._videos_seen.clear()
    yield
    atlas_cache_box.deactivate()


def put(path: Path, data: bytes = CLIP, when: int = 1_700_000_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (when, when))


@pytest.fixture
def folder(tmp_path):
    photos = tmp_path / "photos"
    save(photos / "porto.jpg", scene(1))
    put(photos / "old.mov", when=1_600_000_000)
    put(photos / "trip" / "new clip.MP4", when=1_700_000_000)
    put(photos / ".hidden.mp4")
    put(photos / ".trash" / "gone.mp4")
    put(tmp_path / "outside" / "secret.mp4", b"secret")
    (photos / "link.mp4").symlink_to(tmp_path / "outside" / "secret.mp4")
    (photos / "linked").symlink_to(tmp_path / "outside")
    return photos


@pytest.fixture
def web(tmp_path, folder):
    (tmp_path / "docs").mkdir()
    server = Web(tmp_path / "docs", folder)
    yield server
    server.close()


def get(web, name: str, byte_range: str = "", cookie: bool = True):
    request = urllib.request.Request(f"http://127.0.0.1:{web.server.server_address[1]}/photos/video?f={quote(name)}")
    if cookie:
        request.add_header("Cookie", f"atlas_token={web.site.token}")
    if byte_range:
        request.add_header("Range", byte_range)
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:  # this test's own server
            return reply.status, reply.read(), reply.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def test_the_photos_page_lists_videos_newest_first_without_opening_them(folder, web, monkeypatch):
    opened = []
    real = builtins.open, os.open, Path.open

    def watch(function):
        def wrapper(path, *args, **kwargs):
            if str(path).lower().endswith((".mov", ".mp4", ".m4v")):
                opened.append(str(path))
            return function(path, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(builtins, "open", watch(real[0]))
    monkeypatch.setattr(os, "open", watch(real[1]))
    monkeypatch.setattr(Path, "open", watch(real[2]))
    page = web.get("/pages/photos")
    assert opened == []
    assert page.index("f=trip/new%20clip.MP4") < page.index("f=old.mov") and page.count("data-video aria-label") == 2
    assert "hidden" not in page.split("<h2>Videos</h2>")[1].split("</section>")[0] and "link.mp4" not in page and "secret" not in page
    assert [v.file for v in ap.saved_catalogue(folder).videos] == ["trip/new clip.MP4", "old.mov"]


def test_a_video_is_served_whole_and_in_ranges(web):
    web.get("/pages/photos")
    status, body, headers = get(web, "old.mov")
    assert (status, body, headers["Content-Type"], headers["Accept-Ranges"]) == (200, CLIP, "video/quicktime", "bytes")
    status, body, headers = get(web, "old.mov", "bytes=0-1")
    assert (status, body, headers["Content-Range"], headers["Content-Length"]) == (206, CLIP[:2], f"bytes 0-1/{len(CLIP)}", "2")
    assert get(web, "old.mov", "bytes=70000-")[1] == CLIP[70000:]
    assert get(web, "old.mov", "bytes=-5")[1] == CLIP[-5:]
    assert get(web, "old.mov", f"bytes=5-{len(CLIP) * 2}")[1] == CLIP[5:]
    status, _, headers = get(web, "old.mov", f"bytes={len(CLIP)}-")
    assert status == 416 and headers["Content-Range"] == f"bytes */{len(CLIP)}"
    assert get(web, "trip/new clip.MP4")[2]["Content-Type"] == "video/mp4"


def test_only_listed_videos_inside_the_folder_are_served(folder, web):
    web.get("/pages/photos")
    for name in (".hidden.mp4", ".trash/gone.mp4", "link.mp4", "linked/secret.mp4", "../outside/secret.mp4", "porto.jpg", "no.mp4"):
        assert get(web, name)[0] == 404, name
    assert get(web, "old.mov", cookie=False)[0] != 200
    put(folder / "later.mp4")  # not in the saved list yet
    assert get(web, "later.mp4")[0] == 404
    (folder / "old.mov").unlink()
    (folder / "old.mov").symlink_to(folder.parent / "outside" / "secret.mp4")  # listed, then swapped for a link
    assert get(web, "old.mov")[0] == 404


def test_without_a_key_videos_are_still_shown_and_play(folder, web):
    atlas_cache_box.deactivate()
    assert "f=old.mov" in web.get("/pages/photos")
    assert get(web, "old.mov")[0] == 200


def test_a_folder_of_videos_alone_shows_them(tmp_path):
    put(tmp_path / "v" / "only.m4v")
    (tmp_path / "docs").mkdir()
    server = Web(tmp_path / "docs", tmp_path / "v")
    try:
        assert "f=only.m4v" in server.get("/pages/photos")
    finally:
        server.close()


@pytest.mark.parametrize(
    ("header", "expected"),
    [("", None), ("bytes=0-", (0, 9)), ("bytes=2-4", (2, 4)), ("bytes=-3", (7, 9)), ("bytes=4-2", None), ("bytes=0-1,4-5", None), ("bytes=-", None)],
)
def test_range_headers(header, expected):
    assert atlas_web.byte_range(header, 10) == expected


@pytest.mark.parametrize("header", ["bytes=10-", "bytes=-0"])
def test_a_range_outside_the_file_is_refused(header):
    with pytest.raises(ValueError):
        atlas_web.byte_range(header, 10)
