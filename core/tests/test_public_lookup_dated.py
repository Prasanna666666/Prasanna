"""PRD-Q05 research output: an explicit public lookup states the page's reported publication date, or says it is unknown, and says
when no result exists. Synthetic data only; the link is a fake that returns the Core's reply shape."""

from atlas_home_web import lookup_block

FETCHED = "2026-12-17T16:00:00+00:00"


class _Link:
    def __init__(self, reply):
        self._reply = reply

    def public_lookup(self, query):
        return self._reply


def _page(**extra):
    page = {
        "url": "https://news.example.invalid/a",
        "domain": "news.example.invalid",
        "retrieved_at": FETCHED,
        "text": "Synthetic notice: rate 3.60 percent.",
        "truncated": False,
    }
    page.update(extra)
    return {"result": page}


def test_a_dated_page_shows_its_reported_publication_date_next_to_the_read_time():
    html = lookup_block(_Link(_page(published_at="2026-12-16T12:00:00+00:00")), "mortgage rates")
    assert "From news.example.invalid, read 2026-12-17T16:00:00+00:00." in html
    assert "Page reports published 2026-12-16T12:00:00+00:00." in html
    assert "no publication date" not in html
    assert "not verified and not part of your answer" in html


def test_an_undated_page_says_no_publication_date_is_reported_instead_of_guessing_one():
    html = lookup_block(_Link(_page()), "mortgage rates")
    assert "Page reports no publication date." in html
    assert "published 2026" not in html
    assert "Synthetic notice: rate 3.60 percent." in html


def test_a_reported_date_is_escaped_as_text():
    html = lookup_block(_Link(_page(published_at="<script>alert(1)</script>")), "mortgage rates")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_an_explicit_refusal_is_unavailable_with_no_public_result_and_no_date():
    html = lookup_block(_Link({"code": "forbidden", "message": "Public research is off."}), "mortgage rates")
    assert "Public lookup: unavailable" in html and "Public research is off." in html
    assert "Public lookup result" not in html and "Page reports" not in html


def test_an_unconnected_site_says_so_and_sends_nothing():
    html = lookup_block(None, "mortgage rates")
    assert "Public lookup: unavailable. The Core is not connected. Nothing was sent." in html
    assert "Page reports" not in html


def test_an_empty_or_oversized_query_is_refused_before_any_lookup():
    class _Never:
        def public_lookup(self, query):  # pragma: no cover - must not be reached
            raise AssertionError("no lookup should run")

    assert "Nothing was looked up" in lookup_block(_Never(), "   ")
    assert "Nothing was looked up" in lookup_block(_Never(), "x" * 10_000)
