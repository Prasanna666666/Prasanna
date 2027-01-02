"""UC-026: the visual photo manager through the real Handler: large view, exact and look-alike comparison, reviewed move, copy and trash with
undo, and the saved catalogue, also after a restart. Synthetic pictures only."""

from __future__ import annotations

import errno
import html
import io
import json
import os
import random
import re
import shutil
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_cache_box
import atlas_core_link
import atlas_photos as ap
import test_domains
from conftest import KEY
from PIL import Image
from test_domains import DomainWorld
from test_site_sessions import CHROMIUM
from test_workspaces_web import Web, token

from atlas_core.app import Core


@pytest.fixture(autouse=True)
def sealed_cache():
    atlas_cache_box.activate(bytes(range(32)))  # a synthetic key, never a real one
    yield
    atlas_cache_box.deactivate()


def scene(seed: int, size: tuple[int, int] = (480, 320)) -> Image.Image:
    """A synthetic picture with shapes of its own: random colours, smoothly blended."""
    pick = random.Random(seed)
    small = Image.frombytes("RGB", (6, 4), bytes(pick.randrange(256) for _ in range(72)))
    return small.resize(size, Image.Resampling.BICUBIC)


def save(path: Path, image: Image.Image, when: str = "2025:07:14 10:00:00", **options) -> None:
    exif = Image.Exif()
    exif[ap.EXIF_DATE_TAG] = when
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, exif=exif.tobytes(), **options)


@pytest.fixture
def folder(tmp_path):
    photos = tmp_path / "photos"
    save(photos / "porto.jpg", scene(1), quality=95)
    save(photos / "porto-small.jpg", scene(1, (240, 160)), quality=60)  # the same picture, smaller and recompressed
    shutil.copy(photos / "porto.jpg", photos / "porto copy.jpg")
    save(photos / "sea.jpg", scene(2), when="2024:03:02 09:00:00")
    save(photos / "trip" / "sea.jpg", scene(3), when="2025:07:15 10:00:00")
    return photos


@pytest.fixture
def web(tmp_path, folder):
    (tmp_path / "docs").mkdir()
    server = Web(tmp_path / "docs", folder)
    yield server
    server.close()


def listed(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and not p.relative_to(folder).parts[0].startswith("."))


def catalogue(folder: Path) -> list[str]:
    """The files named by the saved catalogue on the disk, without looking at the folder."""
    return sorted(ap._rows(folder))


def confirm(web: Web, review: str) -> str:
    status, _, where = web.act(("action", "confirm"), token(review))
    assert status == 303
    return unquote(where)


def undo(web: Web, page: str = "/photos/index") -> str:
    ident = re.search(r"name='id' value='([0-9a-f]+)'><button name='action' value='undo'", web.get(page)).group(1)
    return unquote(web.act(("action", "undo"), ("id", ident))[2])


def review(web: Web, action: str, *files: str, **fields: str) -> str:
    status, body, where = web.act(("action", action), *(("f", f) for f in files), *fields.items())
    assert status == 200, unquote(where)
    return body


def test_the_full_sequence_survives_a_restart(tmp_path, folder, web):
    before = {name: (folder / name).read_bytes() for name in listed(folder)}
    wall = web.get("/photos/index")
    assert wall.count("type='checkbox' name='f'") == 5 and "July 2025" in wall and "March 2024" in wall
    assert catalogue(folder) == listed(folder)

    # a move with a taken name: the preview shows the exact places and nothing has moved yet
    body = review(web, "move-review", "sea.jpg", "porto-small.jpg", target="trip")
    assert "Move 2 file(s) to trip" in body and "trip/sea (2).jpg" in body and "trip/porto-small.jpg" in body
    assert listed(folder) == sorted(before)
    assert "Moved 2 file(s) to trip." in confirm(web, body)
    assert listed(folder) == ["porto copy.jpg", "porto.jpg", "trip/porto-small.jpg", "trip/sea (2).jpg", "trip/sea.jpg"] == catalogue(folder)
    assert (folder / "trip" / "sea.jpg").read_bytes() == before["trip/sea.jpg"]

    assert "Copied 1 file(s) to Best/2025." in confirm(web, review(web, "copy-review", "trip/sea (2).jpg", target="Best/2025"))
    assert "Moved 1 file(s) to the trash." in confirm(web, review(web, "trash-review", "porto copy.jpg"))
    expected = ["Best/2025/sea (2).jpg", "porto.jpg", "trip/porto-small.jpg", "trip/sea (2).jpg", "trip/sea.jpg"]
    assert listed(folder) == expected == catalogue(folder)
    web.close()

    again = Web(tmp_path / "docs", folder)  # a new website process: only what is on the disk is left
    try:
        assert "Undone: 1 file(s) put back." in undo(again)  # the trash
        assert (folder / "porto copy.jpg").read_bytes() == before["porto copy.jpg"]
        changes = again.get("/photos/changes")
        idents = re.findall(r"name='id' value='([0-9a-f]+)'", changes)
        assert len(idents) == 2 and "trip/sea (2).jpg to Best/2025/sea (2).jpg" in changes
        assert "moved to the trash" in unquote(again.act(("action", "undo"), ("id", idents[0]))[2])  # the copy
        assert not (folder / "Best").exists()  # the folders the copy had made are gone again
        assert "Undone: 2 file(s) put back." in unquote(again.act(("action", "undo"), ("id", idents[1]))[2])  # the move
        assert {name: (folder / name).read_bytes() for name in listed(folder)} == before
        assert catalogue(folder) == sorted(before)
        assert "already undone" in unquote(again.act(("action", "undo"), ("id", idents[1]))[2])
        assert "value='undo'" not in again.get("/photos/changes")
    finally:
        again.close()


def test_the_selected_photo_is_shown_large_with_its_facts_and_actions(folder, web):
    page = web.get("/photos/view?f=porto.jpg")
    assert "/photos/image?f=porto.jpg" in page and "480 x 320 pixels" in page and "1 identical file(s): compare" in page
    assert re.search(r"id='older' href='([^']+)'", page) and "value='trash-review'" in page
    where = unquote(web.act(("action", "favourite-add"), ("f", "porto.jpg"), ("from", "view"))[2])
    assert where.startswith("/photos/view?f=porto.jpg&notice=Album updated") and "Albums: Favourites" in web.get("/photos/view?f=porto.jpg")
    # Older and Newer stay inside what is being browsed
    only = web.get("/photos/view?f=sea.jpg&year=2024")
    assert "(1 of 1)" in only and "id='older'" not in only and "id='newer'" not in only
    assert "not here any more" in web.get("/photos/view?f=" + quote("../docs/x.jpg"))
    large = ap.thumbnail(folder, "porto.jpg", ap.LARGE_SIZE)
    with Image.open(io.BytesIO(large)) as image:
        assert image.size == (480, 320)
    assert web.call("GET", "/photos/image?f=" + quote("../docs/x.jpg"))[0] == 404


def test_a_sideways_photo_is_shown_the_right_way_up(folder):
    exif = Image.Exif()
    exif[ap.ORIENTATION] = 6
    scene(4).save(folder / "phone.jpg", exif=exif.tobytes())
    with Image.open(io.BytesIO(ap.thumbnail(folder, "phone.jpg", 1600))) as image:
        assert image.size == (320, 480)
    row = next(p for p in ap.catalogued(folder).photos if p.file == "phone.jpg")
    assert (row.width, row.height) == (320, 480)


def test_the_photo_routes_apply_the_walk_exclusions(folder, web):
    save(folder / "Aperture" / "masters" / "old.jpg", scene(5))
    save(folder / ".hidden" / "secret.jpg", scene(6))
    save(folder / "trip" / ".cache" / "x.jpg", scene(7))
    (folder / "linked").symlink_to(folder / "trip")  # a link at a directory level
    (folder / "porto-link.jpg").symlink_to(folder / "porto.jpg")  # a link to a file
    save(folder / ap.TRASH_DIR / "kept-in-trash.jpg", scene(8))
    refused = ["Aperture/masters/old.jpg", ".hidden/secret.jpg", "trip/.cache/x.jpg", "linked/sea.jpg", "porto-link.jpg"]
    for name in refused:
        with pytest.raises(ValueError):
            ap.thumbnail(folder, name)
        assert web.call("GET", "/thumb?f=" + quote(name))[0] == 404
        assert web.call("GET", "/photos/image?f=" + quote(name))[0] == 404
    assert ap.thumbnail(folder, "trip/sea.jpg") and ap.thumbnail(folder, "porto.jpg", ap.LARGE_SIZE)
    # the owner's own trash review still shows its trashed files
    assert ap.thumbnail(folder, ap.TRASH_DIR + "/kept-in-trash.jpg")


def test_browsing_by_year_folder_and_album(folder, web):
    def shown(query):
        return re.findall(r"type='checkbox' name='f' value='([^']+)'", web.get("/photos/index?" + query))

    assert shown("year=2024") == ["sea.jpg"] and shown("folder=trip") == ["trip/sea.jpg"]
    web.act(("action", "album-add"), ("album", "Best"), ("f", "sea.jpg"), ("f", "trip/sea.jpg"))
    assert shown("album=Best") == ["trip/sea.jpg", "sea.jpg"] and shown("album=Best&year=2024") == ["sea.jpg"]
    confirm(web, review(web, "move-review", "sea.jpg", target="trip"))
    assert shown("album=Best") == ["trip/sea.jpg", "trip/sea (2).jpg"]  # an album follows its photos when they move


def test_exact_and_look_alike_photos_are_compared_and_the_owner_picks(folder, web):
    page = html.unescape(web.get("/photos/duplicates"))
    exact, alike = page.split("<h2>Look alike", 1)
    assert "Exact duplicates: 2 identical files" in exact and "480 x 320 pixels" in exact
    assert ": 2 different files" in alike and "240 x 160 pixels" in alike and "of 64 shape points match" in alike
    assert "sea.jpg" not in page  # different pictures are never paired
    assert "checked" not in alike  # nothing is chosen for the trash in advance
    group = [("group", name) for name in re.findall(r"name='group' value='([^']+)'", alike)]
    assert len(group) == 2
    everything = [("f", name) for _, name in group]
    assert "Leave at least one photo" in unquote(web.act(("action", "near-review"), *group, *everything)[2])
    _, body, _ = web.act(("action", "near-review"), *group, ("f", "porto-small.jpg"))
    kept = next(name for _, name in group if name != "porto-small.jpg")
    assert f"Keeping {kept}. Moving to the trash: porto-small.jpg" in body and "most detailed" not in page
    assert "Moved 1 file(s) to the trash." in confirm(web, body)
    assert "No photos that look alike." in web.get("/photos/duplicates") and "porto-small.jpg" not in catalogue(folder)
    trash = web.get("/photos/trash")
    web.act(("action", "restore"), ("id", re.search(r"name='id' value='([0-9a-f]+)'", trash).group(1)))
    assert "porto-small.jpg" in listed(folder) and "porto-small.jpg" in catalogue(folder)


def test_a_change_to_another_folder_is_reviewed_and_undone(tmp_path, folder, web):
    drive = tmp_path / "drive"
    drive.mkdir()
    body = review(web, "move-review", "sea.jpg", target=str(drive))
    assert "outside your photos folder" in body and str(drive / "sea.jpg") in body
    kept = (folder / "sea.jpg").read_bytes()
    confirm(web, body)
    assert (drive / "sea.jpg").read_bytes() == kept and "sea.jpg" not in listed(folder) and "sea.jpg" not in catalogue(folder)
    drive.rename(tmp_path / "unplugged")
    assert "Connect its drive" in undo(web)
    (tmp_path / "unplugged").rename(drive)
    assert "put back" in undo(web) and (folder / "sea.jpg").read_bytes() == kept and "sea.jpg" in catalogue(folder)


def test_a_drive_without_hard_links_gets_a_verified_copy_first(folder, web, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError(errno.EXDEV, "another volume")

    monkeypatch.setattr(ap.os, "link", refuse)
    kept, when = (folder / "sea.jpg").read_bytes(), (folder / "sea.jpg").stat().st_mtime_ns
    confirm(web, review(web, "move-review", "sea.jpg", target="new"))
    assert (folder / "new" / "sea.jpg").read_bytes() == kept and (folder / "new" / "sea.jpg").stat().st_mtime_ns == when
    assert not (folder / "sea.jpg").exists()
    # a copy that does not match is thrown away and the original stays
    monkeypatch.setattr(ap.shutil, "copyfileobj", lambda _source, out, _size: out.write(b"torn"))
    body = review(web, "move-review", "porto.jpg", target="new")
    assert "did not match the original" in confirm(web, body)
    assert (folder / "porto.jpg").exists() and not (folder / "new" / "porto.jpg").exists()
    assert catalogue(folder) == listed(folder)


def test_nothing_is_replaced_when_a_name_is_taken_after_the_review(folder, web):
    body = review(web, "move-review", "porto.jpg", "sea.jpg", target="new")
    (folder / "new").mkdir()
    (folder / "new" / "sea.jpg").write_bytes(b"someone else's")
    assert "nothing was changed" in confirm(web, body)
    assert (folder / "porto.jpg").exists() and (folder / "sea.jpg").exists() and (folder / "new" / "sea.jpg").read_bytes() == b"someone else's"
    # with "leave it", a photo whose name is taken stays and is named in the review
    body = review(web, "move-review", "porto.jpg", "sea.jpg", target="new", clash="skip")
    assert "Move 1 file(s)" in body and "sea.jpg stays where it is" in body


def test_undo_never_replaces_a_file_and_checks_all_files_first(folder, web):
    confirm(web, review(web, "move-review", "porto.jpg", "sea.jpg", target="new"))
    save(folder / "sea.jpg", scene(9))
    assert "Another file is already there" in undo(web)
    assert (folder / "new" / "porto.jpg").exists() and not (folder / "porto.jpg").exists()  # not half undone
    (folder / "sea.jpg").unlink()
    assert "Undone: 2" in undo(web)


@pytest.mark.parametrize("target", ["", "../out", ".hidden", "/", "/no/such/folder", "porto.jpg"])
def test_a_folder_that_cannot_be_used_is_refused(folder, web, target):
    before = listed(folder)
    status, _, where = web.act(("action", "move-review"), ("f", "sea.jpg"), ("target", target))
    assert status == 303 and "notice=" in where and listed(folder) == before


def test_a_link_out_of_the_photos_folder_is_not_followed(tmp_path, folder, web):
    (tmp_path / "elsewhere").mkdir()
    (folder / "door").symlink_to(tmp_path / "elsewhere")
    assert "not a folder in your photos folder" in unquote(web.act(("action", "move-review"), ("f", "sea.jpg"), ("target", "door"))[2])


def test_the_saved_catalogue_is_used_first_and_only_new_files_are_read(tmp_path, folder, monkeypatch):
    ap.catalogued(folder)
    raw = (folder / ap.CACHE_DIR / ap.CATALOGUE_FILE).read_bytes()
    assert b"porto" not in raw  # sealed
    read = []
    real = ap._row
    monkeypatch.setattr(ap, "_row", lambda base, path: read.append(path.name) or real(base, path))
    moved = tmp_path / "other mount"
    folder.rename(moved)  # the drive is now mounted somewhere else
    assert ap.catalogued(folder).state == "unavailable" and len(ap.catalogued(moved).photos) == 5 and read == []
    save(moved / "new.jpg", scene(5))
    os.utime(moved / "sea.jpg", (1, 1))
    assert len(ap.catalogued(moved).photos) == 6 and sorted(read) == ["new.jpg", "sea.jpg"]


def test_opening_the_page_reads_a_limited_number_of_new_photos_and_a_scan_adds_the_rest(folder, web, monkeypatch):
    monkeypatch.setattr(ap.catalogued, "__defaults__", (2,))
    assert "3 new photo(s) are not in the catalogue yet" in web.get("/photos/index")
    assert len(catalogue(folder)) == 2 and len(ap.catalogued(folder, budget=None).photos) == 5
    assert "not in the catalogue yet" not in web.get("/photos/index")


def test_a_running_change_shows_progress_can_be_stopped_and_what_was_done_is_undone(folder, web, monkeypatch):
    names = ["porto.jpg", "sea.jpg", "porto-small.jpg"]
    second, go = threading.Event(), threading.Event()
    real, moved = ap._move, []

    def slow(source, target, digest):
        if moved:
            second.set()
            assert go.wait(20)
        moved.append(source.name)
        real(source, target, digest)

    body = review(web, "move-review", *names, target="new")
    monkeypatch.setattr(ap, "_move", slow)
    _, _, where = web.act(("action", "confirm"), token(body))
    assert second.wait(20) and where.startswith("/photos/changes")
    assert "Working: 1 of 3" in web.get("/photos/changes")
    assert "still running" in unquote(web.act(("action", "trash-review"), ("f", "sea.jpg"))[2])
    web.act(("action", "stop-change"))
    go.set()
    web.site.photo_change.thread.join(20)
    assert moved == names[:2] and "Stopped: 1 left as they were." in web.get("/photos/changes")
    assert catalogue(folder) == listed(folder) and "porto-small.jpg" in listed(folder)
    assert "Undone: 2" in undo(web) and not (folder / "new").exists()


def test_a_crash_part_way_can_be_undone_after_a_restart(folder, web, monkeypatch):
    names = listed(folder)
    photos = ap.catalogued(folder).photos
    plan = ap.plan_transfer(folder, [p for p in photos if p.file in ("porto.jpg", "sea.jpg")], "new", "move", "number")
    real, moved = ap._move, []

    def dies(source, target, digest):
        if moved:
            raise KeyboardInterrupt
        moved.append(source)
        real(source, target, digest)

    monkeypatch.setattr(ap, "_move", dies)
    monkeypatch.setattr(ap, "_relocate", lambda *_: None)  # the process is gone: nothing after the crash runs
    written = []
    record = ap._record
    monkeypatch.setattr(ap, "_record", lambda *a: None if written else (written.append(1), record(*a)))
    with pytest.raises(KeyboardInterrupt):
        ap.run_change(folder, plan, ap.ChangeJob())
    monkeypatch.undo()
    assert "Interrupted." in web.get("/photos/changes")
    assert "Undone: 1" in undo(web, "/photos/changes") and listed(folder) == names
    web.get("/photos/index")
    assert catalogue(folder) == names


def test_a_suggested_album_is_saved_only_when_the_owner_presses_save(folder, web):
    web.act(("action", "label-add"), ("label", "holiday"), ("f", "sea.jpg"), ("f", "trip/sea.jpg"))  # what makes Atlas suggest an album
    page = web.get("/photos/index")
    assert ap.photo_albums(folder) == {}
    form = re.search(r"<form method='post' action='/photos/act'><label>Album name.*?</form>", page).group(0)
    files = [("f", html.unescape(f)) for f in re.findall(r"name='f' value='([^']+)'", form)]
    web.act(("action", "album-add"), ("album", re.search(r"value='([^']*)'", form).group(1)), *files)
    assert len(files) == 2 and list(ap.photo_albums(folder)) == ["holiday"]


def test_the_core_timeline_follows_a_move_and_a_trash_over_the_signed_socket(tmp_path, folder, monkeypatch):
    monkeypatch.setattr(test_domains, "Core", lambda config: Core(replace(config, photos=("photos", folder), photos_key=KEY + "p")))
    for name in listed(folder):
        os.utime(folder / name, (1_767_225_600, 1_767_225_600))  # before the Core's fixed test clock: a photo dated in its future is not counted
    world = DomainWorld(tmp_path)
    core = world.build()
    core.start()
    server = Web(world.docs, folder)
    link = atlas_core_link.CoreLink(world.client())
    server.site.core_link, server.site.core_fetch, server.site.core_post = link, link.fetch, link.post
    try:
        world.enable(core, "photos")

        def counts(expected):  # the Core's own background indexing shares the index, so a read may wait for it
            for _ in range(200):
                core.indexes["photos"].request_scan()
                core.indexes["photos"].run()
                shown = re.search(r"Photos and videos counted: (\d+)", server.get("/photos/timeline"))
                if shown and shown.group(1) == expected:
                    return True
                time.sleep(0.02)
            return False

        assert counts("5")
        confirm(server, review(server, "move-review", "sea.jpg", target="new"))
        assert counts("5")  # moved, not lost
        confirm(server, review(server, "trash-review", "porto copy.jpg"))
        assert counts("4")  # the trash is not part of the library
        undo(server)
        assert counts("5")
    finally:
        server.close()
        core.close()
        world.close()


def test_the_manager_in_a_real_browser(folder, web):
    playwright = pytest.importorskip("playwright.sync_api")
    from test_atlas_web_accessibility import AUDIT

    port = web.server.server_address[1]
    shots = os.environ.get("ATLAS_PHOTO_SHOTS")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_cookies([{"name": "atlas_token", "value": web.site.token, "domain": "127.0.0.1", "path": "/"}])
        page = context.new_page()

        def check(name):
            assert page.evaluate(AUDIT)["problems"] == [], name
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            if shots:
                page.screenshot(path=f"{shots}/{name}.png", full_page=True)

        page.goto(f"http://127.0.0.1:{port}/photos/index?view=records")
        check("wall")
        page.evaluate("document.querySelectorAll('main details').forEach(d => d.open = true)")
        page.get_by_role("link", name="Open porto.jpg").first.click()
        page.locator(".viewer img").wait_for()
        page.wait_for_function("document.querySelector('.viewer img').naturalWidth === 480")
        check("view")
        page.keyboard.press("ArrowRight")
        page.wait_for_url(lambda url: "porto.jpg" not in url)
        page.goto(f"http://127.0.0.1:{port}/photos/duplicates")
        check("compare")
        page.goto(f"http://127.0.0.1:{port}/photos/index")
        page.evaluate("document.querySelectorAll('main details').forEach(d => d.open = true)")
        page.get_by_label("Select sea.jpg").check()
        page.get_by_label("Folder").fill("Trips")
        page.get_by_role("button", name="Review move").click()
        check("review")
        page.get_by_role("button", name="Confirm").click()
        page.get_by_text("Moved 1 file(s) to Trips.").wait_for()
        assert (folder / "Trips" / "sea.jpg").exists()
        page.set_viewport_size({"width": 390, "height": 844})
        check("narrow")
        page.get_by_role("button", name="Undo").click()
        page.get_by_text("Undone: 1 file(s) put back.").wait_for()
        browser.close()
    assert (folder / "sea.jpg").exists()


# ---- R85 item 8 (UC-026): a bounded, cancellable scan with no key; reuse of earlier catalogue rows; history sealed at rest; a filter overflow ----


def test_a_scan_with_no_key_is_bounded_and_can_be_cancelled(folder, monkeypatch):
    atlas_cache_box.deactivate()  # the Keychain key is not available: nothing can be saved
    read, real = [], ap._row
    monkeypatch.setattr(ap, "_row", lambda base, path: read.append(path.name) or real(base, path))
    monkeypatch.setattr(ap, "LOCKED_READ_LIMIT", 2)
    bounded = ap.catalogued(folder, budget=None)
    assert len(read) == 2 and len(bounded.photos) == 2 and bounded.waiting == 3 and not bounded.cancelled
    read.clear()
    stop = threading.Event()
    stop.set()
    cancelled = ap.catalogued(folder, budget=None, cancel=stop)
    assert read == [] and cancelled.cancelled and cancelled.waiting == 0 and not cancelled.coverage_complete and cancelled.checked_entries == 0


def test_a_cancelled_scan_keeps_what_it_read_and_the_next_run_reads_only_the_rest(folder, monkeypatch):
    read, real, stop = [], ap._row, threading.Event()

    def stop_after_two(base, path):
        read.append(path.name)
        if len(read) == 2:
            stop.set()
        return real(base, path)

    monkeypatch.setattr(ap, "_row", stop_after_two)
    first = ap.catalogued(folder, budget=None, cancel=stop)
    assert len(read) == 2 and first.cancelled and len(ap._rows(folder)) == 2
    read.clear()
    monkeypatch.setattr(ap, "_row", lambda base, path: read.append(path.name) or real(base, path))
    assert len(ap.catalogued(folder, budget=None).photos) == 5 and len(read) == 3


def test_a_catalogue_from_an_earlier_format_keeps_its_good_rows(folder, monkeypatch):
    ap.catalogued(folder)
    rows = ap._rows(folder)
    rows["porto.jpg"].pop("look")  # a row the earlier format did not keep: read again, nothing else is
    atlas_cache_box.save_json(folder / ap.CACHE_DIR / ap.CATALOGUE_FILE, "catalogue", {"v": 0, "files": rows})
    read, real = [], ap._row
    monkeypatch.setattr(ap, "_row", lambda base, path: read.append(path.name) or real(base, path))
    assert len(ap.catalogued(folder, budget=None).photos) == 5 and read == ["porto.jpg"]


def test_the_change_history_and_trash_record_are_sealed_at_rest(folder, web):
    confirm(web, review(web, "trash-review", "sea.jpg"))
    for name in (ap.HISTORY, ap.MANIFEST):
        raw = (folder / ap.TRASH_DIR / name).read_bytes()
        assert set(json.loads(raw)) == {"v", "nonce", "ct"} and b"sea" not in raw and b"trash" not in raw
    ((ident, entry),) = ap.trash_entries(folder).items()
    assert entry["file"] == "sea.jpg" and ap.changes(folder)[0]["items"][0]["from"] == "sea.jpg" and ident


def test_a_change_is_refused_without_the_key_and_nothing_moves(folder, web):
    confirm(web, review(web, "trash-review", "porto copy.jpg"))  # a recorded change: the history file exists
    body = review(web, "trash-review", "sea.jpg")
    atlas_cache_box.deactivate()
    before = listed(folder)
    confirm(web, body)
    web.site.photo_change.thread.join(20)
    assert listed(folder) == before and "Keychain key" in web.get("/photos/changes")
    with pytest.raises(ap.WorkspaceError):
        ap.changes(folder)


def test_a_plain_history_from_before_is_read_and_sealed_by_the_next_change(folder, web):
    legacy = {"id": "aa11bb22cc33dd44", "number": 1, "kind": "trash", "at": "2025-01-01T00:00:00+00:00", "state": "done", "done": 0, "made": [], "items": []}
    (folder / ap.TRASH_DIR).mkdir()
    (folder / ap.TRASH_DIR / ap.HISTORY).write_text(json.dumps({"changes": [legacy]}), "utf-8")
    assert [c["id"] for c in ap.changes(folder)] == [legacy["id"]]
    confirm(web, review(web, "trash-review", "sea.jpg"))
    raw = (folder / ap.TRASH_DIR / ap.HISTORY).read_bytes()
    assert set(json.loads(raw)) == {"v", "nonce", "ct"}
    assert sorted(c["id"] for c in ap.changes(folder)) == sorted([legacy["id"], ap.changes(folder)[0]["id"]])


def test_photos_leads_with_one_three_choice_control_and_no_browse_box(folder):
    # UI rule (Dec 2026): Photos has a segmented control of All, Places and Recent, and no browse box or chip row. Nothing is read here.
    found = ap.grid(folder, [], {})
    assert "class='segmented'" in found and ">All</a>" in found and ">Places</a>" in found and ">Recent</a>" in found
    assert "Browse by album" not in found and "pill-row" not in found and "Show all" not in found


def test_old_aperture_index_is_reused_in_pages_without_opening_originals(folder, web, monkeypatch):
    import hashlib
    import sqlite3

    import atlas_photo_legacy

    db = folder / "Aperture" / "data" / "aperture.db"
    db.parent.mkdir(parents=True)
    names = ("porto.jpg", "sea.jpg")
    with sqlite3.connect(db) as connection:
        connection.executescript("""
        PRAGMA user_version=15;
        CREATE TABLE items(id INTEGER PRIMARY KEY, path TEXT, rel_path TEXT, kind TEXT, size INTEGER, mtime REAL, width INTEGER, height INTEGER, taken_at TEXT, taken_exif INTEGER, gps_lat REAL, gps_lon REAL, place TEXT, sha256 TEXT, meta_done INTEGER, missing INTEGER, error TEXT);
        CREATE TABLE file_metadata(item_id INTEGER PRIMARY KEY, sha256 TEXT);
        """)
        for number, name in enumerate(names, 1):
            path = folder / name
            st = path.stat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            connection.execute(
                "INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    number,
                    "/Volumes/OldMac/" + name,
                    name,
                    "image",
                    st.st_size,
                    st.st_mtime,
                    480,
                    320,
                    "2025-07-14 10:00:00",
                    1,
                    None,
                    None,
                    "",
                    None,
                    1,
                    0,
                    None,
                ),
            )
            connection.execute("INSERT INTO file_metadata VALUES(?,?)", (number, digest))
    original = db.read_bytes()
    monkeypatch.setattr(atlas_photo_legacy, "MAX_ROWS", 1)
    monkeypatch.setattr(ap, "_row", lambda *_: pytest.fail("view must reuse old index first, not read original pixels"))
    first = web.get("/photos/index")
    assert "Historical Aperture catalogue version 15: 1 matching saved record" in first and "Load next saved historical catalogue batch" in first
    assert catalogue(folder) == [names[0]]
    status, _, _ = web.call("POST", "/photos/import-catalogue")
    assert status == 303 and catalogue(folder) == sorted(names) and db.read_bytes() == original
    assert "Load next saved historical catalogue batch" not in web.get("/photos/index")


def test_the_whole_earlier_index_is_taken_over_in_the_background(folder, web, monkeypatch):
    import hashlib
    import sqlite3

    import atlas_photo_legacy

    db = folder / "Aperture" / "data" / "aperture.db"
    db.parent.mkdir(parents=True)
    names = ("porto.jpg", "sea.jpg")
    with sqlite3.connect(db) as connection:
        connection.executescript("""
        PRAGMA user_version=15;
        CREATE TABLE items(id INTEGER PRIMARY KEY, rel_path TEXT, kind TEXT, size INTEGER, mtime REAL, width INTEGER, height INTEGER, taken_at TEXT, taken_exif INTEGER,
            gps_lat REAL, gps_lon REAL, place TEXT, sha256 TEXT, meta_done INTEGER, missing INTEGER, error TEXT);
        CREATE TABLE file_metadata(item_id INTEGER PRIMARY KEY, sha256 TEXT);
        """)
        for number, name in enumerate(names, 1):
            stat = (folder / name).stat()
            digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
            row = (number, name, "image", stat.st_size, stat.st_mtime, 480, 320, "2025-07-14 10:00:00", 1, None, None, "", digest, 1, 0, None)
            connection.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
    original = db.read_bytes()
    monkeypatch.setattr(atlas_photo_legacy, "MAX_ROWS", 1)
    monkeypatch.setattr(ap, "_row", lambda *_: pytest.fail("the photos themselves are not read"))
    assert "version 15" in ap.take_over_legacy(folder)
    assert catalogue(folder) == sorted(names) and db.read_bytes() == original and not ap.legacy_has_more(folder)
    assert "Load next saved historical catalogue batch" not in web.get("/photos/index")  # nothing is left for the owner to press


def test_a_heic_photo_is_read_through_the_macs_own_converter(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PIL import Image

    photo = tmp_path / "IMG_1.HEIC"
    photo.write_bytes(b"heic")

    def sips(command, **_):
        assert command[:4] == [ap.SIPS, "-s", "format", "jpeg"] and command[4] == str(photo)
        Image.new("RGB", (30, 20), "blue").save(command[6])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ap, "HEIC_READER", False)
    monkeypatch.setattr(ap, "ALLOWED", ap.ALLOWED | ap.HEIC)
    monkeypatch.setattr(ap.subprocess, "run", sips)
    assert ap.thumbnail(tmp_path, "IMG_1.HEIC").startswith(b"\xff\xd8") and photo.read_bytes() == b"heic"
    row = ap._row(tmp_path, photo)
    assert (row["width"], row["height"]) == (30, 20)


def test_a_long_run_of_non_image_rows_does_not_stall_the_historical_import(folder, web, monkeypatch):
    import hashlib
    import sqlite3

    import atlas_photo_legacy

    db = folder / "Aperture" / "data" / "aperture.db"
    db.parent.mkdir(parents=True)
    names = ("porto.jpg", "sea.jpg")
    with sqlite3.connect(db) as connection:
        connection.executescript("""
        PRAGMA user_version=15;
        CREATE TABLE items(id INTEGER PRIMARY KEY, path TEXT, rel_path TEXT, kind TEXT, size INTEGER, mtime REAL, width INTEGER, height INTEGER, taken_at TEXT, taken_exif INTEGER, gps_lat REAL, gps_lon REAL, place TEXT, sha256 TEXT, meta_done INTEGER, missing INTEGER, error TEXT);
        CREATE TABLE file_metadata(item_id INTEGER PRIMARY KEY, sha256 TEXT);
        """)
        # 100000 synthetic non-image rows come first: a page must walk past them, not abort on them
        connection.executemany(
            "INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(n, "/Volumes/OldMac/clip.mov", "clip.mov", "video", 1, 1.0, 0, 0, None, 0, None, None, "", None, 1, 0, None) for n in range(1, 100001)],
        )
        for number, name in enumerate(names, 100001):
            path = folder / name
            st = path.stat()
            connection.execute(
                "INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    number,
                    "/Volumes/OldMac/" + name,
                    name,
                    "image",
                    st.st_size,
                    st.st_mtime,
                    480,
                    320,
                    "2025-07-14 10:00:00",
                    1,
                    None,
                    None,
                    "",
                    None,
                    1,
                    0,
                    None,
                ),
            )
            connection.execute("INSERT INTO file_metadata VALUES(?,?)", (number, hashlib.sha256(path.read_bytes()).hexdigest()))
    monkeypatch.setattr(atlas_photo_legacy, "MAX_WINDOWS", 2)  # 1000 saved ids per call, so the walk must resume
    first = ap.import_legacy(folder)
    state = ap._legacy_state(folder)
    assert "More saved rows are available" in first and catalogue(folder) == [] and type(state["next_id"]) is int and state["next_id"] == 1000
    for _ in range(200):
        if not ap.legacy_has_more(folder):
            break
        ap.import_legacy(folder)
    assert not ap.legacy_has_more(folder) and catalogue(folder) == sorted(names)
    assert "Load next saved historical catalogue batch" not in web.get("/photos/index")


def test_stop_before_and_during_directory_traversal_and_bounded_locked_view(folder, monkeypatch):
    stop = threading.Event()
    stop.set()
    result = ap.catalogued(folder, budget=None, cancel=stop, progress=lambda _: pytest.fail("visited after Stop"))
    assert result.cancelled and result.checked_entries == 0 and not result.coverage_complete
    stop.clear()
    result = ap.catalogued(folder, budget=None, cancel=stop, progress=lambda count: stop.set() if count == 2 else None)
    assert result.cancelled and result.checked_entries == 2 and not result.coverage_complete
    atlas_cache_box.deactivate()
    monkeypatch.setattr(ap, "VIEW_ENTRY_LIMIT", 2)
    bounded = ap.catalogued(folder, budget=None)
    assert bounded.checked_entries == 2 and not bounded.coverage_complete and "key unavailable" in bounded.catalogue_notice


def test_duplicate_pages_and_review_keeps_only_the_displayed_members(folder, web, monkeypatch):
    shutil.copy(folder / "sea.jpg", folder / "sea-copy.jpg")
    monkeypatch.setattr(ap, "MAX_GROUPS", 1)
    page = html.unescape(web.get("/photos/duplicates"))
    assert "Page 1 of 2" in page and "Next groups" in page and "radio" in page
    next_page = html.unescape(web.get("/photos/duplicates?page=2"))
    assert "Page 2 of 2" in next_page and "Previous groups" in next_page
    # Display a group of two; a third file appears before the review. The new
    # file must not be added silently to the chosen group.
    page = next(p for p in (page, next_page) if "porto copy.jpg" in p)
    digest = re.search(r"name='group' value='([0-9a-f]{64})'", page).group(1)
    shutil.copy(folder / "porto.jpg", folder / "porto-new.jpg")
    status, body, _ = web.act(("action", "duplicates-review"), ("group", digest), ("keep", "porto.jpg"), ("member", "porto.jpg"), ("member", "porto copy.jpg"))
    assert status == 200 and "porto copy.jpg" in body and "porto-new.jpg" not in body and "Keeping porto.jpg" in body
    (folder / "porto.jpg").unlink()
    assert "changed" in confirm(web, body) and (folder / "porto copy.jpg").is_file() and (folder / "porto-new.jpg").is_file()


def test_map_and_saved_model_curator_are_visual_local_and_reviewed(folder, web):
    photos = {p.file: p for p in ap.catalogued(folder).photos}
    rows = ap._rows(folder)
    rows["porto.jpg"].update(place="Porto, PT", lat=41.15, lon=-8.61)
    ap._save_rows(folder, rows)
    places = web.get("/photos/places")
    assert "Offline approximate GPS map" in places and "Porto, PT" in places and "photos/index?place=Porto" in places
    assert "http://" not in places and "https://" not in places
    first, second = photos["porto.jpg"], photos["sea.jpg"]
    # Synthetic saved image model features only, no fresh model inference.
    ap.save_cache(folder, {first.digest: {"clip": [1.0] + [0.0] * 511}, second.digest: {"clip": [0.99, 0.1] + [0.0] * 510}}, {first.digest, second.digest})
    page = html.unescape(web.get("/photos/curator"))
    assert "Possible visual album" in page and "no fresh inference or downloads" in page and "similarity" in page
    assert ap.photo_albums(folder) == {}
    fields = [
        ("action", "curator-album"),
        ("album", "Reviewed suggestions"),
        ("f", first.file),
        ("f", second.file),
        ("basis", first.digest + ":" + first.file),
        ("basis", second.digest + ":" + second.file),
    ]
    assert "No file was moved" in unquote(web.act(*fields)[2])
    assert set(ap.photo_albums(folder)["Reviewed suggestions"]) == {first.digest, second.digest}
    save(folder / second.file, scene(9))
    assert "changed" in unquote(web.act(*fields)[2])
    assert set(ap.photo_albums(folder)["Reviewed suggestions"]) == {first.digest, second.digest}


def test_unknown_historical_format_does_not_fall_back_to_original_reads(folder, web, monkeypatch):
    import sqlite3

    db = folder / "Aperture" / "data" / "aperture.db"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA user_version=999")
    before = db.read_bytes()
    monkeypatch.setattr(ap, "_row", lambda *_: pytest.fail("unknown old format must not trigger indexing"))
    page = web.get("/photos/index")
    assert "Historical catalogue format not supported" in page and catalogue(folder) == [] and db.read_bytes() == before


def test_real_discovery_stop_is_responsive_on_photo_page(folder, web, monkeypatch):
    import atlas_index

    entered, release = threading.Event(), threading.Event()
    real_walk = ap._walk_catalogue

    def held_walk(base, result, limit, stopped, progress):
        def held_progress(count):
            progress(count)
            if count == 1:
                entered.set()
                assert release.wait(5)

        yield from real_walk(base, result, limit, stopped, held_progress)

    monkeypatch.setattr(ap, "_walk_catalogue", held_walk)
    assert atlas_index.start_scan(folder, web.site.scan, use_clip=False)
    try:
        assert entered.wait(5)
        page = web.get("/photos/index")
        assert "1 directory entries visited" in page and "Stop scan" in page
        status, _, _ = web.call("POST", "/photos/stop")
        assert status == 303 and web.site.scan.stop_requested.is_set()
    finally:
        release.set()
    for _ in range(500):
        if web.site.scan.snapshot()["status"] != "running":
            break
        time.sleep(0.01)
    assert web.site.scan.snapshot()["status"] == "stopped" and web.site.scan.snapshot()["visited"] == 1


def _finished(job):
    for _ in range(500):
        if job.snapshot()["status"] != "running":
            return job.snapshot()
        time.sleep(0.01)
    pytest.fail("the scan did not end")


def test_a_stopped_scan_still_says_how_many_discovered_photos_are_waiting(folder, web, monkeypatch):
    import atlas_index

    real = ap._row
    monkeypatch.setattr(ap, "_row", lambda base, path: web.site.scan.stop_requested.set() or real(base, path))  # Stop after the first file
    assert atlas_index.start_scan(folder, web.site.scan, use_clip=False)
    done = _finished(web.site.scan)
    assert done["status"] == "stopped" and done["remaining_known"] == 4
    monkeypatch.setattr(ap.catalogued, "__defaults__", (0,))  # opening the page reads nothing more, so the scan's own line is what says it
    page = web.get("/photos/index")
    assert "Scan incomplete; 4 discovered photos still waiting, and unvisited entries may remain." in page


def test_a_capped_scan_without_the_key_says_how_many_discovered_photos_are_waiting(folder, web, monkeypatch):
    import atlas_index

    atlas_cache_box.deactivate()
    monkeypatch.setattr(ap, "LOCKED_READ_LIMIT", 2)
    assert atlas_index.start_scan(folder, web.site.scan, use_clip=False)
    done = _finished(web.site.scan)
    assert done["status"] == "partial" and done["remaining_known"] == 3
    assert "Scan incomplete; 3 discovered photos still waiting" in web.get("/photos/index")


def test_an_old_index_that_gave_nothing_never_stops_the_background_read(tmp_path):
    import sqlite3

    folder = tmp_path / "old-index"
    db = folder / "Aperture" / "data" / "aperture.db"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA user_version=999")
    save(folder / "one.jpg", scene(1))
    assert ap.catalogued(folder, seconds=2).photos == []  # the page itself reads nothing while an old index is there
    assert [p.file for p in ap.catalogued(folder, budget=None).photos] == ["one.jpg"]  # the scan reads the photos
    save(folder / "two.jpg", scene(2))
    assert sorted(p.file for p in ap.catalogued(folder, budget=None).photos) == ["one.jpg", "two.jpg"]  # and it goes on next time
