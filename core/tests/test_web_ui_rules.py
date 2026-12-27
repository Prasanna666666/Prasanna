"""Website UI rules (owner direction, Dec 2026): the website follows the same rules as the native apps.

Only what is served is checked: no search box outside Home, no explanation paragraph under the Photos header, the Atlas green accent in the
served stylesheet, the Page visuals drawn from the Core's GET /v1/pages/{page} (no list of text), and Settings in six plain sections. Synthetic data only.
"""

from __future__ import annotations

import http.client
import http.server
import re
import threading

import atlas_page_web
import atlas_web
import pytest

NON_HOME = ("/photos/index", "/health", "/finance", "/travel", "/settings")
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


def test_settings_has_six_plain_sections_in_order(served):
    port, site = served
    _, html = _get(port, site, "/settings")
    labels = re.findall(r"<section><h2>([^<]+)</h2>", html)
    assert labels == ["Assistant", "Your data", "Insights", "Appearance", "Notifications", "More"], labels
    assert "class='card'" not in html.split("<main", 1)[1]


def test_page_draws_visuals_from_the_core_and_no_text_list():
    value = {
        "status": "ok",
        "page": "money",
        "summary": {"currency": "EUR"},
        "visuals": [
            {"kind": "timeline", "title": "Spending by month", "value": "EUR 300.00", "items": [{"label": "2026-11", "value": "EUR 300.00"}, {"label": "2026-10", "value": "EUR 150.00"}]},
            {"kind": "ring", "title": "Share of the last two months", "value": "67%", "items": [{"label": "2026-11", "value": "EUR 300.00"}]},
        ],
        "insights": [],
    }
    link = _FakeLink(value)
    html = atlas_page_web.block(link, "money")
    assert link.asked == ["/v1/pages/money"]
    assert "data-kind='timeline'" in html and "data-kind='ring'" in html
    assert "class='figure'>67%" in html
    assert "style='width:100%'" in html and "style='width:50%'" in html  # bars are proportions of the largest item
    assert "<p" not in html  # no explanation paragraph


def test_page_with_no_source_shows_one_button_only():
    html = atlas_page_web.block(_FakeLink({"status": "no_source", "visuals": []}), "health")
    assert html.count("<a ") == 1 and "class='btn'" in html and "href='/consent'" in html
    assert "<p>" in html and html.count("<section") == 0


def test_page_with_no_core_shows_the_same_one_button():
    html = atlas_page_web.block(None, "travel")
    assert html.count("<a ") == 1 and "href='/consent'" in html
