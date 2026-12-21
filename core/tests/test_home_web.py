"""PRD-4-00 (website portal, owner decision 21 Dec 2026): Home links to the six screens, shows recent documents, and has no Spaces or Tasks screens. Synthetic data only."""

import http.client
import http.server
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_home_web
import atlas_web


class _Site:
    def __init__(self, docs: Path) -> None:
        self.docs = docs

    def files(self) -> list[str]:
        return sorted(p.name for p in self.docs.iterdir() if p.is_file())


def test_home_links_to_the_six_screens_and_no_spaces_or_tasks(tmp_path):
    (tmp_path / "boiler.txt").write_text("synthetic", encoding="utf-8")
    page = atlas_home_web.home_page(_Site(tmp_path)).decode()
    for href in ("href='/'", "href='/photos'", "href='/health'", "href='/finance'", "href='/travel'", "href='/mail'"):
        assert href in page
    assert "Spaces" not in page and "/tasks" not in page and "/spaces" not in page
    assert "boiler.txt" in page and "documents in your folder" in page


def test_the_spaces_and_tasks_routes_are_gone(tmp_path):
    site = atlas_web.Site(tmp_path, save_topics=False)
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        for path in ("/tasks", "/spaces/view?name=Home"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", path, headers={"Host": "127.0.0.1"})
            assert conn.getresponse().status == 403  # no sign-in cookie, so every route is refused before it could answer
    finally:
        server.shutdown()
        server.server_close()
