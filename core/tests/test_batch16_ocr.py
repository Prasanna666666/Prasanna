"""UC-L05 owner OCR review page: drafts live in an owner-session store (in memory, not encrypted at rest) and are shown at
/attachments/review with text, page, confidence and engine. Confirm and correct are owner-only and feed only confirmed text.

Synthetic text only. No OCR engine runs; drafts are literal strings supplied by the test."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

from datetime import UTC, datetime  # noqa: E402

from atlas_attachment_web import ROUTES, DraftStore, render_review, review_post  # noqa: E402

from atlas_core.attachment_answer import ConfirmedOcrText, answer_confirmed_ocr  # noqa: E402
from atlas_core.errors import CoreError  # noqa: E402
from atlas_core.gate import LanguageIn, ModelAnswer  # noqa: E402

_EVIDENCE = "att-" + "b" * 32
_TEXT = "The Maple Lantern invoice total is 14.27 EUR."


class _Model:
    def __init__(self):
        self.seen: list[str] = []

    def generate(self, context):
        context.revalidate()
        (cited,) = context.passages
        self.seen.append(cited["text"])
        return ModelAnswer(
            cited["text"], ({"evidence": cited["evidence"], "quote": cited["text"]},), LanguageIn(detected="en", requested="en", confidence=0.95)
        )


def _clock():
    return datetime(2026, 12, 23, tzinfo=UTC)


def _store_with_one(text: str = _TEXT) -> tuple[DraftStore, str]:
    store = DraftStore()
    draft_id = store.add(_EVIDENCE, page=2, text=text, confidence=0.82, engine="local_ocr_worker")
    return store, draft_id


def test_the_review_page_is_the_only_route_and_no_core_api_route_is_added():
    assert frozenset({"/attachments/review"}) == ROUTES
    assert all(not route.startswith("/v1/") for route in ROUTES)


def test_a_new_draft_is_listed_as_pending_with_its_text_page_confidence_and_engine():
    store, draft_id = _store_with_one()
    (row,) = store.pending()
    assert row["id"] == draft_id
    assert (row["page"], row["confidence"], row["engine"], row["text"]) == (2, 0.82, "local_ocr_worker", _TEXT)
    assert row["status"] == "pending_owner_review"


def test_the_review_page_shows_text_and_confidence_and_offers_confirm_and_correct_controls():
    store, draft_id = _store_with_one()
    body = render_review(store).decode("utf-8")
    assert _TEXT in body
    assert "0.82" in body and "local_ocr_worker" in body and "page 2" in body.lower()
    assert f"value='{draft_id}'" in body
    assert "name='decision' value='confirm'" in body
    assert "name='decision' value='correct'" in body
    assert "name='corrected_text'" in body


def test_recognised_text_is_escaped_on_the_page():
    store, _ = _store_with_one("<script>alert(1)</script> total 9.00")
    body = render_review(store).decode("utf-8")
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_confirming_a_draft_removes_it_from_pending_and_keeps_a_confirmed_text_to_answer_from():
    store, draft_id = _store_with_one()
    notice = review_post(store, {"draft_id": draft_id, "decision": "confirm"})
    assert "confirmed" in notice.lower()
    assert store.pending() == []
    confirmed = store.confirmed(draft_id)
    assert isinstance(confirmed, ConfirmedOcrText)
    model = _Model()
    result = answer_confirmed_ocr(confirmed, "What is the Maple Lantern invoice total?", lambda: True, model, _clock)
    assert model.seen == [_TEXT]
    assert result["review"]["decision"] == "confirm"


def test_correcting_a_draft_answers_only_from_the_corrected_text_and_names_the_changed_part():
    store, draft_id = _store_with_one()
    review_post(store, {"draft_id": draft_id, "decision": "correct", "corrected_text": "The Maple Lantern invoice total is 14.72 EUR."})
    assert store.pending() == []
    model = _Model()
    result = answer_confirmed_ocr(store.confirmed(draft_id), "What is the total?", lambda: True, model, _clock)
    assert model.seen == ["The Maple Lantern invoice total is 14.72 EUR."]
    assert result["review"]["corrected_parts"] == [{"recognised": "14.27", "confirmed": "14.72"}]


@pytest.mark.parametrize(
    "form",
    [
        {"draft_id": "missing", "decision": "confirm"},
        {"draft_id": "", "decision": "confirm"},
        {"decision": "confirm"},
        {"draft_id": "x", "decision": "accept"},
    ],
)
def test_an_unknown_draft_or_decision_is_refused_and_changes_nothing(form):
    store, _ = _store_with_one()
    with pytest.raises(CoreError):
        review_post(store, form)
    assert len(store.pending()) == 1


def test_a_correction_without_text_or_a_confirm_that_carries_text_is_refused():
    store, draft_id = _store_with_one()
    with pytest.raises(CoreError):
        review_post(store, {"draft_id": draft_id, "decision": "correct", "corrected_text": ""})
    with pytest.raises(CoreError):
        review_post(store, {"draft_id": draft_id, "decision": "confirm", "corrected_text": "Other."})
    assert len(store.pending()) == 1


def test_an_invalid_draft_is_refused_when_recorded():
    store = DraftStore()
    with pytest.raises(CoreError):
        store.add(_EVIDENCE, page=0, text=_TEXT, confidence=0.5, engine="local_ocr_worker")
    with pytest.raises(CoreError):
        store.add(_EVIDENCE, page=1, text=_TEXT, confidence=1.5, engine="local_ocr_worker")
    assert store.pending() == []


def test_a_new_owner_session_store_does_not_see_earlier_drafts():
    store, _ = _store_with_one()
    assert len(store.pending()) == 1
    assert DraftStore().pending() == []  # in-memory only: a new session starts empty


def test_the_page_says_when_nothing_is_waiting_for_review():
    body = render_review(DraftStore()).decode("utf-8")
    assert "No recognised text is waiting for review" in body
