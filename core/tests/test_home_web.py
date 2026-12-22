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


def test_home_is_the_chat_only_with_no_sections_documents_or_spaces(tmp_path):
    (tmp_path / "boiler.txt").write_text("synthetic", encoding="utf-8")
    page = atlas_home_web.home_page(_Site(tmp_path)).decode()
    assert "action='/chat'" in page and "name='q'" in page
    for gone in ("Recently added", "boiler.txt", "documents in your folder", "Spaces", "/tasks", "/spaces"):
        assert gone not in page, gone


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


def test_the_internet_switch_offers_connect_when_off_and_disconnect_when_on(tmp_path):
    site = _Site(tmp_path)
    off = atlas_home_web.home_page(site, internet=False).decode()
    assert "action='/internet/connect'" in off and "Internet: off (connect)" in off
    on = atlas_home_web.home_page(site, internet=True).decode()
    assert "action='/internet/disconnect'" in on and "Internet: on (disconnect)" in on
    unknown = atlas_home_web.home_page(site, internet=None).decode()
    assert "Internet: the Core is not connected." in unknown and "/internet/" not in unknown


def test_the_answer_sits_above_the_question_box(tmp_path):
    page = atlas_home_web.home_page(_Site(tmp_path), core_html="<p>Rent payment: 412.30 EUR.</p>").decode()
    assert page.index("Rent payment: 412.30 EUR.") < page.index("action='/chat'")
