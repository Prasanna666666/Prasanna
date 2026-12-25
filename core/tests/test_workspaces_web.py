"""The Photos and Documents workspaces through the real Handler. Synthetic files only."""

from __future__ import annotations

import http.client
import http.server
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_cache_box
import atlas_web
from PIL import Image


@pytest.fixture(autouse=True)
def sealed_cache():
    atlas_cache_box.activate(bytes(range(32)))  # a synthetic key, never a real one
    yield
    atlas_cache_box.deactivate()


class Web:
    def __init__(self, docs: Path, photos: Path) -> None:
        self.site = atlas_web.Site(docs, photos=photos)
        handler = type("H", (atlas_web.Handler,), {"site": self.site})
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, method: str, path: str, form: list[tuple[str, str]] | None = None) -> tuple[int, str, str]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        headers = {"Cookie": f"{atlas_web.COOKIE}={self.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        connection.request(method, path, urlencode(form) if form else None, headers)
        reply = connection.getresponse()
        body = reply.read().decode("utf-8", "replace")
        connection.close()
        return reply.status, body, reply.headers.get("Location", "")

    def get(self, path: str) -> str:
        status, body, _ = self.call("GET", path)
        assert status == 200, (path, body)
        return body

    def act(self, *form: tuple[str, str]) -> tuple[int, str, str]:
        return self.call("POST", "/photos/act", list(form))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.site.close()


@pytest.fixture
def web(tmp_path):
    docs, photos = tmp_path / "docs", tmp_path / "photos"
    docs.mkdir()
    photos.mkdir()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(photos / "beach.png")
    (photos / "beach_copy.png").write_bytes((photos / "beach.png").read_bytes())
    Image.new("RGB", (8, 8), (30, 30, 200)).save(photos / "sea.png")
    (docs / "rent.txt").write_text("Synthetic lease\nRent EUR 950.00 is due on 2026-01-05.\n")
    (docs / "note.md").write_text("Synthetic note with nothing dated.\n")
    server = Web(docs, photos)
    try:
        yield server, docs, photos
    finally:
        server.close()


def token(body: str) -> tuple[str, str]:
    return "token", re.search(r"name='token' value='([^']+)'", body).group(1)


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


def test_grid_multi_select_albums_and_labels_move_nothing(web):
    server, _, photos = web
    page = server.get("/photos/index")
    assert page.count("type='checkbox' name='f'") == 3 and "/thumb?f=sea.png" in page
    status, _, where = server.act(("action", "album-add"), ("album", "Summer"), ("f", "beach.png"), ("f", "sea.png"))
    assert status == 303 and "Album" in where
    album = server.get("/photos/index?album=Summer")
    assert album.count("type='checkbox' name='f'") == 3  # an album holds pictures by content, so the identical copy is in it too
    server.act(("action", "album-remove"), ("album", "Summer"), ("f", "sea.png"))
    assert server.get("/photos/index?album=Summer").count("type='checkbox' name='f'") == 2
    server.act(("action", "label-add"), ("label", "holiday"), ("f", "sea.png"))
    assert "label: holiday" in server.get("/photos/index")
    assert files(photos) == ["beach.png", "beach_copy.png", "sea.png"]


def test_duplicates_trash_needs_a_single_use_review_and_restores(web):
    server, _, photos = web
    compare = server.get("/photos/duplicates")
    digest = re.search(r"name='group' value='([0-9a-f]{64})'", compare).group(1)
    assert "8 x 8 pixels" in compare
    status, review, _ = server.act(
        ("action", "duplicates-review"), ("group", digest), ("keep", "beach.png"), ("member", "beach.png"), ("member", "beach_copy.png")
    )
    assert status == 200 and "beach_copy.png" in review and "beach_copy.png" in files(photos)
    confirm = (("action", "confirm"), token(review))
    server.act(*confirm)
    assert files(photos) == ["beach.png", "sea.png"]
    assert "already+used" in server.act(*confirm)[2].replace("%20", "+")
    trash = server.get("/photos/trash")
    ident = re.search(r"name='id' value='([0-9a-f]+)'", trash).group(1)
    server.act(("action", "restore"), ("id", ident))
    assert files(photos) == ["beach.png", "beach_copy.png", "sea.png"] and "trash is empty" in server.get("/photos/trash")


def test_a_changed_file_is_not_trashed_and_restore_never_replaces(web):
    server, _, photos = web
    _, review, _ = server.act(("action", "trash-review"), ("f", "sea.png"))
    Image.new("RGB", (8, 8), (1, 2, 3)).save(photos / "sea.png")
    assert "changed" in server.act(("action", "confirm"), token(review))[2]
    assert "sea.png" in files(photos)
    _, review, _ = server.act(("action", "trash-review"), ("f", "sea.png"))
    server.act(("action", "confirm"), token(review))
    Image.new("RGB", (8, 8), (9, 9, 9)).save(photos / "sea.png")
    newer = (photos / "sea.png").read_bytes()
    ident = re.search(r"name='id' value='([0-9a-f]+)'", server.get("/photos/trash")).group(1)
    assert "already%20there" in server.act(("action", "restore"), ("id", ident))[2]
    assert (photos / "sea.png").read_bytes() == newer and ident in server.get("/photos/trash")


def test_rename_is_reviewed_and_refuses_an_existing_name_or_a_path(web):
    server, _, photos = web
    for bad in ("beach", "../out"):
        status, _, where = server.act(("action", "rename-review"), ("name", bad), ("f", "sea.png"))
        assert status == 303 and where
    _, review, _ = server.act(("action", "rename-review"), ("name", "harbour"), ("f", "sea.png"))
    assert "sea.png" in files(photos)
    server.act(("action", "confirm"), token(review))
    assert files(photos) == ["beach.png", "beach_copy.png", "harbour.png"]


def test_document_browser_collections_facts_and_ask_about_this(web):
    server, docs, _ = web
    assert "href='/documents'" in server.get("/documents")
    record = server.get("/documents?f=rent.txt")
    assert "Original text" in record and "Synthetic lease" in record and "EUR 950.00" in record and "2026-01-05" in record
    status, _, where = server.call("POST", "/documents/collection", [("file", "rent.txt"), ("collection", "Home"), ("action", "add")])
    assert status == 303 and "c=Home" in where
    listed = server.get("/documents?c=Home")
    assert "rent.txt" in listed and "note.md" not in listed
    assert "/home?file=rent.txt" in record
    home = server.get("/home?file=rent.txt")
    assert "About rent.txt" in home and "Connect the Core" in home
    assert "not in your documents folder" in server.get("/home?file=..%2Fphotos%2Fsea.png")
    assert files(docs) == ["note.md", "rent.txt"]
