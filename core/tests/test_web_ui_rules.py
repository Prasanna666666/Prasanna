"""Website UI rules (owner direction, Dec 2026): the website follows the same rules as the native apps.

Only what is served is checked: no search box outside Home, no explanation paragraph under the Photos header, the Atlas green accent in the
served stylesheet, the Page visuals drawn from the Core's GET /v1/pages/{page} (no list of text), Settings in six plain sections, Home with no
paragraph (the chat, one line and the starters), Travel with trip cards and the map and no form, and no inline event handler on Settings. Synthetic data only.
"""

from __future__ import annotations

import http.client
import http.server
import importlib.util
import re
import threading

import atlas_page_web
import atlas_travel_web
import atlas_web
import pytest
from test_site_sessions import CHROMIUM

HAVE_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None
NON_HOME = ("/photos/index", "/pages/health", "/pages/money", "/pages/travel", "/pages/today", "/pages/energy", "/pages/documents", "/settings")
SHELL_SEARCH = "id='pal-input'"  # the Quick find dialog that every page carries in the shared frame; it is not a search box on the page


class _FakeLink:
    def __init__(self, value):
        self.value = value
        self.asked = []

    def fetch(self, path):
        self.asked.append(path)
        return self.value


@pytest.fixture
def served(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)
    site.mail_connect = None
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], site
    server.shutdown()
    server.server_close()


def _get(port, site, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path, headers={"Host": "127.0.0.1", "Cookie": f"{atlas_web.COOKIE}={site.token}"})
    response = conn.getresponse()
    text = response.read().decode("utf-8", "replace")
    conn.close()
    return response.status, text


def test_no_search_box_outside_home(served):
    port, site = served
    for path in NON_HOME:
        status, html = _get(port, site, path)
        assert status == 200, path
        for tag in re.findall(r"<input[^>]*type=['\"]search['\"][^>]*>", html):
            assert SHELL_SEARCH in tag, (path, tag)


def test_photos_header_has_no_explanation_paragraph(served):
    port, site = served
    status, html = _get(port, site, "/photos/index")
    assert status == 200
    main = html[html.index("<main") :]
    head = main[: main.index("class='segmented'")]  # everything between the Photos header and its one control
    assert "<p" not in head, head[:300]
    body = main[main.index("class='segmented'") :]
    assert "Browse by album" not in body and "pill-row" not in body  # the page markup, not the stylesheet


def test_photos_has_one_three_choice_control(served):
    port, site = served
    _, html = _get(port, site, "/photos/index")
    segmented = re.search(r"<nav class='segmented'[^>]*>(.*?)</nav>", html)
    assert segmented is not None
    assert re.findall(r"<a [^>]*>([^<]+)</a>", segmented.group(1)) == ["All", "Places", "Recent"]


def test_served_stylesheet_uses_the_atlas_green(served):
    port, site = served
    _, html = _get(port, site, "/settings")
    for token in ("--accent:#14675c", "--paper:#f4f6f3", "--rail:#0f2b27", 'data-theme="dark"'):
        assert token in html, token


def test_settings_is_one_page_with_the_connections_first_and_the_rest_under_more(served):
    port, site = served
    _, html = _get(port, site, "/settings")
    body = html.split("<main", 1)[1]
    assert "role='radiogroup' aria-label='Settings'" not in body
    assert body.index("<h2>Connections</h2>") < body.index("Internet") < body.index("<summary>More</summary>")
    assert "class='card'" not in body


def test_settings_keeps_update_now_and_how_often_in_view(tmp_path):
    import types

    import atlas_setup_web

    row = {"watcher_id": "documents", "state": "active", "cadence_minutes": 5, "updated_at": None}
    link = types.SimpleNamespace(fetch=lambda path: {"watchers": [row]} if path == "/v1/watchers" else None)
    page = atlas_setup_web.settings_page(types.SimpleNamespace(docs=tmp_path, photos=tmp_path, core_link=link)).decode()
    shown = page.split("<summary>More</summary>")[0]
    assert "Update now" in shown and "Update every" in shown


def test_page_draws_visuals_from_the_core_and_no_text_list():
    value = {
        "status": "ok",
        "page": "money",
        "summary": {"currency": "EUR"},
        "visuals": [
            {
                "kind": "timeline",
                "title": "Spending by month",
                "value": "EUR 300.00",
                "items": [{"label": "2026-11", "value": "EUR 300.00"}, {"label": "2026-10", "value": "EUR 150.00"}],
            },
            {"kind": "ring", "title": "Share of the last two months", "value": "67%", "items": [{"label": "2026-11", "value": "EUR 300.00"}]},
        ],
        "insights": [],
    }
    link = _FakeLink(value)
    html = atlas_page_web.block(link, "money")
    assert link.asked == ["/v1/pages/money"]
    assert "data-kind='timeline'" in html
    assert "Spent in November" in html and "€300" in html  # the figure leads, in the owner's own way of writing money
    assert "*1.000)" in html and "*0.500)" in html  # bars are proportions of the largest item
    assert "<p" not in html  # no explanation paragraph


def test_page_with_no_source_says_in_one_line_that_nothing_is_there():
    html = atlas_page_web.block(_FakeLink({"status": "no_source", "visuals": []}), "health")
    assert html.startswith("<section class='empty-frame' data-kind='empty'>")
    assert re.sub(r"<[^>]+>", "", html).strip() == "Nothing here yet."
    assert "<a " not in html and "<button" not in html and "Allow" not in html and "Connect" not in html


def test_page_with_no_core_shows_the_same_frame():
    html = atlas_page_web.block(None, "travel")
    assert "empty-frame" in html and "<a " not in html and "Connect" not in html


def test_empty_money_page_has_no_button_and_one_line():
    page_html = atlas_page_web.block(_FakeLink({"status": "no_source", "visuals": []}), "money")
    assert "<button" not in page_html and "<a " not in page_html
    assert page_html.count("<p>") == 1
    assert "empty-frame" in page_html


_TRIPS = [
    {"id": "t1", "title": "Lisbon week", "latitude": 38.72, "longitude": -9.14, "detail": "Flight booked"},
    {"id": "t2", "title": "No place yet", "latitude": None, "longitude": None, "detail": "Draft"},
    {"id": "t3", "title": "Kyoto", "latitude": "35.01", "longitude": "135.77", "detail": "Hotel in Gion"},
    {"id": "t4", "title": "Bad", "latitude": 120, "longitude": 10, "detail": "Out of range"},
    {"id": "t5", "title": "Only longitude", "latitude": 10, "detail": "Missing latitude"},
]


def test_travel_map_draws_one_pin_per_item_with_coordinates_and_skips_the_rest():
    value = {"status": "ok", "page": "travel", "visuals": [{"kind": "map", "title": "Trips", "value": "", "items": _TRIPS}]}
    html = atlas_page_web.block(_FakeLink(value), "travel")
    assert "data-kind='map'" in html and len(re.findall(r"class='pin[ ']", html)) == 2
    assert "Lisbon week" in html and "Kyoto" in html and "Hotel in Gion" in html
    assert "No place yet" not in html and "Out of range" not in html and "Only longitude" not in html


def test_travel_map_draws_no_pins_and_no_legend_when_nothing_has_a_place():
    value = {"status": "ok", "page": "travel", "visuals": [{"kind": "map", "title": "Trips", "items": [_TRIPS[1]]}]}
    html = atlas_page_web.block(_FakeLink(value), "travel")
    assert "class='pin'" not in html and "map-legend" not in html and "<svg" in html


def test_travel_map_has_no_outside_url_script_or_form():
    value = {"status": "ok", "page": "travel", "visuals": [{"kind": "map", "title": "Trips", "items": _TRIPS}]}
    html = atlas_page_web.block(_FakeLink(value), "travel")
    assert "http" not in html and "//" not in html and "src=" not in html
    assert "<script" not in html and "<form" not in html and "<input" not in html


_PARAGRAPH = re.compile(r"<p[\s>]")
_INLINE_HANDLER = re.compile(r"<[a-zA-Z][^>]*\son[a-zA-Z]+\s*=")


def _body(html):
    """The page's own content: inside <main>, so the shared frame (sidebar, Quick find dialog, footer) is not counted."""
    return html[html.index("<main") : html.index("</main>")]


def test_home_has_no_paragraph_only_the_chat_one_line_and_the_starters(served):
    port, site = served
    status, html = _get(port, site, "/home")
    assert status == 200
    assert _PARAGRAPH.search(_body(html)) is None, _PARAGRAPH.search(_body(html)).start()
    assert "How can I help?" not in html and "id='home-ask'" in html and "class='starters'" not in html
    assert "class='sugg'" not in html  # no canned prompts: only what the owner's own records say is coming up
    assert _INLINE_HANDLER.search(_body(html)) is None


def test_travel_page_has_no_form_and_shows_trip_cards_and_the_map():
    value = {"status": "ok", "page": "travel", "visuals": [{"kind": "map", "title": "Trips", "items": _TRIPS}]}
    records = {
        "records": [{"id": "t1", "version": 1, "title": "Lisbon week", "fields": {"starts": "2027-03-01T09:00:00+01:00", "ends": "2027-03-05T18:00:00+01:00"}}]
    }

    def fetch(path):
        return records if path == "/v1/records/travel" else value if path == "/v1/pages/travel" else None

    html = atlas_travel_web.overview(fetch).decode()
    assert "class='trip-card" in html and "Lisbon week" in html
    assert len(re.findall(r"class='pin[ ']", _body(html))) == 2 and "data-kind='map'" in html  # pins are the Core's map items with coordinates
    content = _body(html)
    assert "<form" not in content and "<input" not in content and "<button" not in content
    assert "Your trips" not in content and "Booking preview" not in content


def test_travel_page_served_has_no_form(served):
    port, site = served
    status, html = _get(port, site, "/travel?view=records")
    assert status == 200 and "<form" not in _body(html)  # the page's content; the frame's Quick find form is not the page


def test_settings_has_no_inline_event_handler_and_the_theme_button_uses_a_data_attribute(served):
    port, site = served
    _, html = _get(port, site, "/settings")
    assert _INLINE_HANDLER.search(_body(html)) is None, _INLINE_HANDLER.search(_body(html)).group(0)
    assert "data-theme-pick" in html and "<script nonce=" in html


_TEXT_FIELD = re.compile(r"<(textarea|select)\b|<input(?![^>]*type=['\"]?(hidden|checkbox|submit|button|file)\b)[^>]*>", re.IGNORECASE)


@pytest.mark.parametrize("path", ["/settings", "/pages/photos"])
def test_settings_and_photos_render_no_text_field_and_no_form_except_buttons(served, path):
    """Owner direction: Settings and Photos have no typed fields. Each action is one button; the chat is the only text entry."""
    port, site = served
    status, html = _get(port, site, path)
    assert status == 200
    content = _body(html)
    field = _TEXT_FIELD.search(re.sub(r"<input type='radio'[^>]*>", "", content))  # a tab is a choice, not a place to type
    assert field is None, field.group(0)
    for form in re.findall(r"<form\b.*?</form>", content, re.DOTALL):
        assert "<button" in form, form[:200]


def test_photos_nav_opens_the_photos_page_and_its_one_button_scans(served):
    import atlas_shell

    port, site = served
    assert ("photos", "Photos", "/pages/photos") in [(k, label, path) for k, label, path, _ in atlas_shell.SECTIONS]
    status, html = _get(port, site, "/pages/photos")
    assert status == 200 and "action='/photos/scan'" in html and "Scan photos" in html
    assert html.count("action='/photos/scan'") == 1 and "/photos/index" not in html.split("<main", 1)[1]


FRAME = """() => {
  const main = document.querySelector('main'), box = main.getBoundingClientRect(), title = main.querySelector('h1');
  const at = title && title.getBoundingClientRect();
  return [Math.round(box.left), Math.round(box.width), at ? Math.round(at.top + at.height / 2) : null, at ? Math.round(at.left) : null,
          document.documentElement.scrollWidth <= window.innerWidth];
}"""


@pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")
@pytest.mark.parametrize("width", [1440, 390])
def test_every_page_stands_in_the_same_frame(served, width):
    """UI-01, measured in a real browser: the same left edge and width, the title at the same place, and nothing wider than the window."""
    from playwright.sync_api import sync_playwright

    port, site = served
    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=CHROMIUM)
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_cookies([{"name": atlas_web.COOKIE, "value": site.token, "url": f"http://127.0.0.1:{port}"}])
        page, seen = context.new_page(), {}
        for path in NON_HOME:
            page.goto(f"http://127.0.0.1:{port}{path}")
            seen[path] = page.evaluate(FRAME)
        browser.close()
    assert len({tuple(found) for found in seen.values()}) == 1 and seen["/settings"][4] is True, seen


def test_a_page_with_nothing_of_its_own_still_ends_in_cards_to_tap():
    import atlas_page_web

    link = _FakeLink({"status": "no_source", "visuals": []})
    html = atlas_page_web.page(link, "travel").decode()
    assert "Nothing here yet." in html and "<div class='fill'>" in html and "What trips do I have coming up?" in html
