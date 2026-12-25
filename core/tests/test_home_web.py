"""PRD-4-00 (website portal, owner decision 21 Dec 2026): Home links to the six screens, shows recent documents, and has no Spaces or Tasks screens. Synthetic data only."""

import http.client
import http.server
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_home_web
import atlas_web
import pytest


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


# Composer: attach a file to the question (tests/test_home_attachment.py), camera and microphone shown with an honest disabled state


def test_the_composer_shows_attach_camera_and_microphone_with_the_honest_reason(tmp_path):
    page = atlas_home_web.home_page(_Site(tmp_path)).decode()
    assert "formaction='/attach' formenctype='multipart/form-data'" in page and "name='attach' form='home-ask'" in page
    assert "accept='.docx,.gif,.jpeg,.jpg,.md,.pdf,.png,.txt,.webp'" in page
    for label in ("Camera", "Microphone"):
        assert "disabled aria-describedby=" in page and f">{label}</button>" in page
    assert page.count("needs permission on this computer") == 2
    assert "getUserMedia" not in page and "mediaDevices" not in page  # no capture is started from the page


class _FileCore:
    """A Core stand-in for one chosen document: documents consent on, and the local model's verified quote for that exact text."""

    def __init__(self, quote: str) -> None:
        self.quote = quote
        self.posts = []

    def fetch(self, path):
        if path == "/v1/consent":
            return {
                "grants": [{"source_type": "documents", "grant_id": "grant-docs", "revoked": False}],
                "sources": [{"source_type": "documents", "os_access": "granted"}],
            }
        return None

    def task(self, task_id, part):
        return None

    def post(self, path, body):
        self.posts.append((path, body))
        return {"status": "verified_quotes", "original_sha256": body["original_sha256"], "quotes": [self.quote]}


@pytest.fixture
def web(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)
    site.core_link = _FileCore("Repair invoice total: EUR 120.00")
    atlas_web.Handler.site = site
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site, docs
    httpd.shutdown()
    httpd.server_close()
    site.close()


def _request(port, method, path, cookie, body=b"", content_type=""):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "127.0.0.1", "Cookie": f"{atlas_web.COOKIE}={cookie}", "Content-Length": str(len(body))}
    if content_type:
        headers["Content-Type"] = content_type
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    text = response.read().decode("utf-8", "replace")
    location = response.getheader("Location")
    conn.close()
    return response.status, location, text


def test_enter_asks_because_ask_is_the_first_submit_button_of_the_question_form():
    page = atlas_home_web.home_page(SimpleNamespace(core_link=_FileCore(""), docs=None)).decode()
    ask = page.index("form='home-ask' class='send' aria-label='Ask'")
    assert "type='submit'" not in page[page.index("<form id='home-ask'") : page.index("</form>", page.index("<form id='home-ask'"))]
    assert ask < page.index("name='agent' value='1'") < page.index("name='search_only' value='1'")


def test_example_questions_only_fill_the_box_and_leave_once_there_is_a_draft_or_an_answer(tmp_path):
    fresh = atlas_home_web.home_page(_Site(tmp_path)).decode()
    assert fresh.count("href='/home?draft=") == len(atlas_home_web.STARTERS)
    for page in (atlas_home_web.home_page(_Site(tmp_path), draft="x"), atlas_home_web.home_page(_Site(tmp_path), core_html="<p>x</p>")):
        assert "/home?draft=" not in page.decode()
