"""PRD-4-00 (website portal, owner decision 21 Dec 2026): Home links to the six screens, shows recent documents, and has no Spaces or Tasks screens. Synthetic data only."""

import html
import http.client
import http.server
import re
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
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


def test_the_answer_sits_above_the_question_box(tmp_path):
    page = atlas_home_web.home_page(_Site(tmp_path), core_html="<p>Rent payment: 412.30 EUR.</p>").decode()
    assert page.index("Rent payment: 412.30 EUR.") < page.index("action='/chat'")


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


def test_enter_asks_because_the_send_arrow_is_the_only_submit_button_of_the_question_form():
    page = atlas_home_web.home_page(SimpleNamespace(core_link=_FileCore(""), docs=None)).decode()
    start = page.index("<form id='home-ask'")
    form = page[start : page.index("</form>", start)]
    assert form.count("type='submit'") == 1 and "class='send' aria-label='Ask'" in form  # Enter in the box submits the first submit button, which asks


def test_home_renders_no_select_file_input_checkbox_or_search_input_only_the_chat_box(tmp_path):
    page = atlas_home_web.home_page(_Site(tmp_path)).decode()
    for gone in ("<select", "type='file'", "type='checkbox'", "type='search'", "name='attach'", "name='temporary'", "name='also_web'", "name='choice'",
                 "name='agent'", "/internet/", "Quick find", "id='pal-input'", "id='palette'", "Camera", "Microphone", "model-picker"):
        assert gone not in page, gone
    assert page.count("<input") == 1 and "type='text' name='q'" in page  # the one text box
    assert "How can I help?" not in page and "class='starters'" not in page  # Home shows no heading and no starter prompts


def test_a_message_list_renders_user_and_assistant_turns_with_the_claude_layout_classes(tmp_path):
    user = atlas_chat_web._asked("task-1", {"objective": "What did the boiler cost?"})  # the owner's bubble, on the right
    assistant = "<div class='answer'><p class='reply'>It cost 120 pounds.</p></div>"  # the answer, unboxed, on the left
    page = atlas_home_web.home_page(_Site(tmp_path), core_html=user + assistant).decode()
    log = page[page.index("<div class='chat-log'>") : page.index("<div class='composer'>")]
    assert log.index("<p class='bubble you'>What did the boiler cost?</p>") < log.index("<div class='answer'><p class='reply'>It cost 120 pounds.</p></div>")
    css = atlas_home_web.HOME_CSS
    assert ".home .bubble.you{align-self:flex-end" in css and ".home .answer{margin:0" in css  # user right, answer left with no box
    assert ".home .bar .send{" in css and "var(--brand)" in css  # the green is the send button only
    assert ".home .reply{font-size:1rem" in css


def test_the_empty_state_renders_the_greeting_and_four_suggestion_cards(tmp_path):
    page = atlas_home_web.home_page(_Site(tmp_path)).decode()
    hero = page[page.index("<section class='hero'>") : page.index("</section>")]
    assert re.search(r"<h2 class='greet'>Good (morning|afternoon|evening|night)</h2>", hero)  # the greeting, in the serif, above the composer
    assert hero.count("<svg") == 1  # only the Atlas mark sits in the greeting
    cards = re.findall(r"<button type='submit' class='sugg' name='q' value='([^']+)'>", page)
    assert cards == ["Plan my trip", "What is due this week", "Summarise my health", "Find a receipt"]  # one card each, sent as the question
    assert page.index("id='home-ask'") < page.index("class='suggestions'")  # the cards sit below the composer
    assert page.count("action='/chat'") == 5  # each card posts its question, and the box asks the same way
    assert "<section class='hero'>" not in atlas_home_web.home_page(_Site(tmp_path), core_html="<p>x</p>").decode()  # a conversation shows no greeting


def test_home_has_no_starter_prompts_and_no_example_questions_in_any_state(tmp_path):
    for page in (
        atlas_home_web.home_page(_Site(tmp_path)).decode(),
        atlas_home_web.home_page(_Site(tmp_path), draft="x").decode(),
        atlas_home_web.home_page(_Site(tmp_path), core_html="<section>x</section>").decode(),
    ):
        assert "/home?draft=" not in page and "class='starters'" not in page


def test_home_renders_no_paragraph_and_only_the_greeting_and_the_cards_outside_the_chat_input(tmp_path):
    page = atlas_home_web.home_page(_Site(tmp_path)).decode()
    content = page[page.index("<main") : page.index("</main>")]  # the page's own content; the shared sidebar is not counted
    assert re.search(r"<p[\s>]", content) is None  # no paragraph element (an SVG path is not one)
    visible = re.sub(r"<(script|style)\b.*?</\1>", "", content, flags=re.S | re.I)
    visible = html.unescape(re.sub(r"<[^>]+>", " ", visible)).replace("\u2191", "")  # the send arrow is the send control's glyph
    visible = " ".join(visible.split())
    greeting = next(g for g in ("Good morning", "Good afternoon", "Good evening", "Good night") if visible.startswith(g))
    assert visible == " ".join([greeting, *(label for label, _, _ in atlas_home_web.SUGGESTIONS)]), visible  # the greeting, then the four cards and nothing else
    assert "placeholder='Ask Atlas anything about your week, money or trips'" in content and "id='home-ask'" in content
