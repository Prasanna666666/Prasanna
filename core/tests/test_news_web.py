"""UC-053 ordinary local news form/rendering over the existing typed Core endpoints.

No publisher is contacted. The selected feed follows the Core's preview contract; these tests exercise the view with synthetic linked results.
"""

from datetime import UTC, date, datetime

import atlas_news_web as news

from atlas_core.news_desk import briefing_payload
from atlas_core.news_file import imported_feed

TODAY = date(2026, 12, 14)
NEWS_TEXT = """<feed>
<entry><title>Fixture announcement</title><link href="https://news.example.invalid/releases/1"/><published>2026-12-13T10:00:00Z</published><category term="announcement"/></entry>
<entry><title>Fixture analysis</title><link href="https://news.example.invalid/analysis/1"/><published>2026-12-13T11:00:00Z</published><category term="analysis"/>
<summary>The publisher discusses implications.</summary></entry>
<entry><title>Fixture rumour</title><link href="https://news.example.invalid/rumour/1"/><updated>2026-12-13T12:00:00Z</updated><category term="rumour"/></entry>
<entry><title>Fixture conflicting tags</title><link href="https://news.example.invalid/other/1"/><published>2026-12-13T12:00:00Z</published>
<category term="analysis"/><category term="rumour"/></entry>
<entry><title>Fixture announcement</title><link href="https://news.example.invalid/releases/1?utm_source=tracking"/><published>2026-12-13T10:00:00Z</published><category term="announcement"/></entry>
</feed>"""


class Link:
    def __init__(self):
        self.calls = []
        self.catalogue = briefing_payload(TODAY)
        self.feed_result = imported_feed(NEWS_TEXT, datetime(2026, 12, 14, tzinfo=UTC))

    def fetch(self, path):
        self.calls.append(("GET", path))
        assert path == news.CATALOGUE_API
        return self.catalogue

    def post(self, path, body):
        self.calls.append(("POST", path, body))
        assert path == news.FEED_API
        assert body == {"feed": NEWS_TEXT}
        return self.feed_result


def test_topic_view_discloses_catalogue_date_and_partial_coverage():
    link = Link()
    result = news.page(link, TODAY, "models").decode()
    assert "Dated editorial catalogue through 2026-12-12" in result
    assert "not live or verified news" in result
    assert "1 of 2 returned stories shown" in result
    assert "Gemini" in result and "GPT-6.3 Astra" not in result
    assert "Announcement" in result and "rel='noopener noreferrer'" in result
    assert link.calls == [("GET", news.CATALOGUE_API)]  # no selected file or external request at startup


def test_selected_feed_shows_publisher_roles_dates_sources_and_exact_dedup_count():
    link = Link()
    output = news.preview(link, TODAY, {"feed": NEWS_TEXT, "topic": "models"}).decode()
    assert link.calls == [("POST", news.FEED_API, {"feed": NEWS_TEXT}), ("GET", news.CATALOGUE_API)]
    assert "4 of 5 entries accepted; 1 excluded" in output
    assert "0 accepted headlines beyond the display limit" in output
    assert all(f"data-coverage-kind='{kind}'" in output for kind in news.KINDS)
    assert "Rumour · unverified" in output and "Updated only: 2026-12-13" in output
    assert "Publisher's excerpt, not an Atlas finding" in output
    assert output.count("Fixture announcement") == 1
    assert "https://news.example.invalid/releases/1" in output
    assert "utm_source" not in output and NEWS_TEXT not in output
    assert "Nothing is saved by Atlas or sent to a publisher" in output
    link.calls.clear()
    fresh = news.page(link, TODAY).decode()
    assert "Fixture rumour" not in fresh and link.calls == [("GET", news.CATALOGUE_API)]


def test_unknown_dates_empty_and_unavailable_states_do_not_invent_live_coverage():
    link = Link()
    link.catalogue = {"catalogue_through": "2026-12-12", "omitted": 0, "stories": []}
    empty = news.page(link, date(2027, 2, 1)).decode()
    assert "No entries in this view" in empty and "No conclusion about today&#x27;s events" in empty
    link.catalogue = {"stories": []}
    assert "Catalogue date unavailable" in news.page(link, TODAY).decode()
    link.catalogue = None
    assert "Catalogue unavailable" in news.page(link, TODAY).decode()
    assert "The Core is not connected" in news.page(None, TODAY).decode()


def test_refused_or_oversize_feed_does_not_leave_a_preview_or_call_another_source():
    link = Link()
    assert "at most 24 KB" in news.preview(link, TODAY, {"feed": "ø" * 24_000}).decode()
    assert link.calls == [("GET", news.CATALOGUE_API)]
    link.calls.clear()
    link.feed_result = None
    assert "No headlines were saved" in news.preview(link, TODAY, {"feed": NEWS_TEXT}).decode()
    assert link.calls == [("POST", news.FEED_API, {"feed": NEWS_TEXT}), ("GET", news.CATALOGUE_API)]


def test_feed_counts_and_unsafe_links_are_not_misrepresented():
    link = Link()
    link.feed_result = {**link.feed_result, "omitted": 1}
    html = news.preview(link, TODAY, {"feed": NEWS_TEXT}).decode()
    assert "feed coverage could not be confirmed" in html and "Fixture rumour" not in html
    assert "href=" not in news._source("https://example.invalid:8000/article", "source")
    assert "&lt;tag&gt;" in news._source("https://source.example.invalid/article", "<tag>")


def test_news_file_picker_and_coverage_filters_in_chromium():
    """Browser drives the rendered page, its actual file picker/form script and category controls.

    The test routes every request to an in-process synthetic website adapter or refuses it. Production routing and signed-link allowlist
    are separately integrated by the owner of the shared website handler.
    """
    from urllib.parse import parse_qs, urlsplit

    import pytest
    from test_site_sessions import CHROMIUM

    playwright = pytest.importorskip("playwright.sync_api")
    if CHROMIUM is None:
        pytest.skip("chromium is not installed")
    link = Link()
    posted = []
    other_requests = []
    base = "http://atlas.invalid"

    def respond(route):
        parsed = urlsplit(route.request.url)
        if parsed.netloc != "atlas.invalid":
            other_requests.append(route.request.url)
            return route.abort()
        if parsed.path == news.ROUTE:
            topic = parse_qs(parsed.query).get("topic", [""])[0]
            return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=news.page(link, TODAY, topic))
        if parsed.path == news.PREVIEW and route.request.method == "POST":
            form = {key: values[0] for key, values in parse_qs(route.request.post_data or "").items()}
            posted.append(form)
            return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=news.preview(link, TODAY, form))
        return route.abort()  # local fonts and assets not needed for this isolated view test

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 800})
            page.route("**/*", respond)
            page.goto(base + news.ROUTE)
            page.get_by_role("link", name="AI models").click()
            page.wait_for_url("**topic=models**", wait_until="commit")
            assert page.get_by_text("1 of 2 returned stories shown").is_visible()
            page.evaluate("document.querySelectorAll('main details').forEach(d => d.open = true)")
            page.locator("#news-file").set_input_files({"name": "selected.xml", "mimeType": "text/xml", "buffer": NEWS_TEXT.encode()})
            assert not posted  # selecting a file alone sends nothing
            with page.expect_navigation():
                page.get_by_role("button", name="Preview feed").click()
            assert len(posted) == 1 and posted[0]["topic"] == "models"
            # HTML normalises form control line endings to CRLF. The preview route normalises XML before passing it on.
            assert posted[0]["feed"].replace("\r\n", "\n") == NEWS_TEXT
            assert link.calls[-2] == ("POST", news.FEED_API, {"feed": NEWS_TEXT})
            page.get_by_role("button", name="Rumours (1)").click()
            assert page.get_by_text("1 of 4 returned headlines shown").is_visible()
            assert page.get_by_text("Fixture rumour").is_visible()
            assert not page.get_by_text("Fixture analysis", exact=True).is_visible()
            page.get_by_role("button", name="All headlines (4)").click()
            assert page.get_by_text("Fixture analysis", exact=True).is_visible()
            page.locator("#news-interest").fill("implications")
            assert page.get_by_text("1 of 4 returned headlines shown").is_visible()
            assert page.get_by_text("Fixture analysis", exact=True).is_visible()
            page.locator("#news-days").select_option(TODAY.isoformat())
            assert page.get_by_text("0 of 4 returned headlines shown").is_visible()
            page.locator("#news-days").select_option("")
            page.locator("#news-interest").fill("")
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
            page.get_by_role("link", name="Clear preview").click()
            page.get_by_text("Fixture rumour").first.wait_for(state="detached")
            assert not other_requests
        finally:
            browser.close()


def test_form_crlf_preserves_logical_selected_xml():
    link = Link()
    output = news.preview(link, TODAY, {"feed": NEWS_TEXT.replace("\n", "\r\n")}).decode()
    assert link.calls[0] == ("POST", news.FEED_API, {"feed": NEWS_TEXT})
    assert "Fixture rumour" in output


def test_multiple_selected_files_merge_only_checked_results_and_disclose_partial_coverage():
    import json

    class Multi(Link):
        def post(self, path, body):
            self.calls.append(("POST", path, body))
            assert path == news.FEED_API
            stamp = datetime(2026, 12, 14, tzinfo=UTC)
            if body["feed"] == "unavailable fixture":
                return None
            return imported_feed(body["feed"], stamp)

    link = Multi()
    second = NEWS_TEXT.replace("Fixture analysis", "Different claim at same source")
    html = news.preview(link, TODAY, {"feeds": json.dumps([NEWS_TEXT, second, "unavailable fixture"])}).decode()
    assert "2 of 3 selected files returned usable previews; 1 unavailable" in html
    assert "4 repeated source occurrences removed; 1 conflicting source records withheld" in html
    assert html.count("Fixture announcement") == 1
    assert "Conflicting source evidence" in html and "Different claim at same source" in html and "Fixture analysis" in html
    assert "Selected file 3: Unavailable" in html
    assert html.index("Conflicting source evidence") < html.index("Different claim at same source")
    assert "<h3>Different claim at same source</h3>" not in html  # not a normal headline
    assert "3 unique non-conflicting headlines shown" in html
    assert "different URLs may still describe the same event" in html
    assert [call[:2] for call in link.calls] == [("POST", news.FEED_API)] * 3 + [("GET", news.CATALOGUE_API)]
    link.calls.clear()
    html = news.preview(link, TODAY, {"feeds": json.dumps(["x" * 24001])}).decode()
    assert "at most 24 KB" in html and link.calls == [("GET", news.CATALOGUE_API)]


def test_selected_public_feed_read_only_when_requested_and_refusal_honest():
    class Public(Link):
        def post(self, path, body):
            self.calls.append(("POST", path, body))
            assert path == news.PUBLIC_FEED_API and body == {"url": "https://press.example.org/topics.xml"}
            return self.feed_result

    link = Public()
    assert "Read selected public feed" in news.page(link, TODAY).decode()
    assert link.calls == [("GET", news.CATALOGUE_API)]
    link.calls.clear()
    html = news.preview(link, TODAY, {"public_url": "https://press.example.org/topics.xml"}).decode()
    assert "Public feed read" in html and "one selected public feed read now" in html and "Not comprehensive or verified news" in html
    assert "Fixture analysis" in html and "No article links were fetched" in html
    assert link.calls == [("POST", news.PUBLIC_FEED_API, {"url": "https://press.example.org/topics.xml"}), ("GET", news.CATALOGUE_API)]
    link.calls.clear()
    link.feed_result = None
    html = news.preview(link, TODAY, {"public_url": "https://press.example.org/topics.xml"}).decode()
    assert "No live coverage is claimed" in html and "Fixture analysis" not in html
    link.calls.clear()
    html = news.preview(link, TODAY, {"public_url": "https://press.example.org/topics.xml?private=fixture"}).decode()
    assert "without a query or fragment" in html and link.calls == [("GET", news.CATALOGUE_API)]
