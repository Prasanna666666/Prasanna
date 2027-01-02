"""UC-L05 (R19 follow-up): the owner's review page reads recognised document text from the Core and confirms one draft bound to its
exact text (file, page, scan version and digest). Nothing is kept on the website; correction has no Core route and is not offered.
The Core is a stub here; synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_attachment_web as web
import pytest

DIGEST = "a" * 64
VERSION = "b" * 64
DRAFT = {
    "file_id": "d" + "c" * 24,
    "page": 2,
    "scan_version": VERSION,
    "excerpt": "Invoice total 14.72 EUR <b>",
    "confidence": 0.91,
    "region": [0.1, 0.2, 0.5, 0.05],
    "draft_digest": DIGEST,
}


class Core:
    def __init__(self, drafts=None, confirm_answer=None):
        self.calls = []
        self.drafts = [DRAFT] if drafts is None else drafts
        self.confirm_answer = {"reviewed": True} if confirm_answer is None else confirm_answer

    def post(self, path, body):
        self.calls.append((path, body))
        if path == web.DRAFTS_PATH:
            return {"drafts": self.drafts}
        if path == web.REVIEW_PATH:
            return self.confirm_answer
        return None


def test_the_review_page_is_served_and_the_core_routes_are_the_documented_ones():
    assert frozenset({"/attachments/review"}) == web.ROUTES
    assert web.DRAFTS_PATH == "/v1/library/scan-drafts" and web.REVIEW_PATH == "/v1/library/scan-drafts/review"


def test_find_asks_the_core_for_the_document_scope_and_returns_unreviewed_drafts():
    core = Core([DRAFT, dict(DRAFT, page=3, reviewed=True)])
    drafts = web.find(core.post, "invoice")
    assert core.calls == [(web.DRAFTS_PATH, {"query": "invoice", "scope": ["documents"]})]
    assert [d["page"] for d in drafts] == [2]


def test_find_returns_none_when_the_core_does_not_answer_in_shape():
    assert web.find(lambda path, body: None, "invoice") is None
    assert web.find(lambda path, body: {"unexpected": 1}, "invoice") is None


def test_the_page_shows_page_confidence_and_text_escaped_with_a_confirm_and_no_correction():
    html = web.render("invoice", [DRAFT]).decode("utf-8")
    assert "Page 2" in html and "0.91" in html
    assert "&lt;b&gt;" in html and "<b>" not in html.split("<body>")[1].split("ocr-text")[1]
    assert "Confirm this text" in html
    assert "Save correction" not in html and "corrected_text" not in html
    for name, value in (("file_id", DRAFT["file_id"]), ("page", "2"), ("scan_version", VERSION), ("draft_digest", DIGEST)):
        assert f"name='{name}' value='{value}'" in html


def test_a_low_confidence_line_says_a_clearer_copy_is_needed():
    html = web.render("invoice", [dict(DRAFT, better_copy_needed=True)]).decode("utf-8")
    assert "A clearer copy of this page is needed" in html


def test_the_page_says_when_the_core_or_the_search_has_nothing():
    assert "not available" in web.render("invoice", None).decode("utf-8")
    assert "Search for words" in web.render("", None).decode("utf-8")
    assert "No unreviewed recognised text" in web.render("invoice", []).decode("utf-8")


def test_confirm_posts_the_exact_draft_identity_and_reports_the_core_answer():
    core = Core()
    notice = web.review_post(core.post, {"file_id": DRAFT["file_id"], "page": "2", "scan_version": VERSION, "draft_digest": DIGEST, "decision": "confirm"})
    assert core.calls == [(web.REVIEW_PATH, {"file_id": DRAFT["file_id"], "page": 2, "expected_version": VERSION, "draft_digest": DIGEST, "reviewed": True})]
    assert notice == "Recognised text confirmed. Answers can now use it."


def test_a_core_refusal_is_reported_as_not_confirmed():
    core = Core(confirm_answer={"reviewed": False})
    notice = web.review_post(core.post, {"file_id": DRAFT["file_id"], "page": "2", "scan_version": VERSION, "draft_digest": DIGEST, "decision": "confirm"})
    assert "did not confirm" in notice


@pytest.mark.parametrize(
    "form",
    [
        {"decision": "confirm"},
        {"file_id": DRAFT["file_id"], "page": "two", "scan_version": VERSION, "draft_digest": DIGEST, "decision": "confirm"},
        {"file_id": DRAFT["file_id"], "page": "2", "scan_version": VERSION, "draft_digest": DIGEST, "decision": "correct", "corrected_text": "x"},
    ],
)
def test_an_incomplete_or_correction_form_is_refused_and_sends_nothing(form):
    core = Core()
    web.review_post(core.post, form)
    assert core.calls == []


def test_the_page_shows_where_the_line_is_on_the_page():
    html = web.render("invoice", [DRAFT]).decode("utf-8")
    assert "line at 10% from the left, 20% from the top, 50% wide" in html


def test_a_line_without_a_region_says_its_position_is_not_given():
    html = web.render("invoice", [dict(DRAFT, region=None)]).decode("utf-8")
    assert "position not given" in html
