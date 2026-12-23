"""UC-L05 owner OCR review: recognised text is kept with its page, confidence and engine; only the owner's confirmed text is answered from.

Synthetic text only. No OCR engine is invoked: the draft is a literal string supplied by the test."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest

from atlas_core.attachment_answer import answer_confirmed_ocr, record_ocr_draft, review_ocr_draft
from atlas_core.errors import CoreError
from atlas_core.gate import LanguageIn, ModelAnswer

_EVIDENCE = "att-" + "a" * 32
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


def _draft(**changes):
    fields = {"page": 2, "text": _TEXT, "confidence": 0.82, "engine": "local_ocr_worker"} | changes
    return record_ocr_draft(_EVIDENCE, **fields)


def test_a_recognised_line_keeps_its_page_confidence_and_engine_until_the_owner_reviews_it():
    draft = _draft()
    assert (draft.page, draft.confidence, draft.engine, draft.text) == (2, 0.82, "local_ocr_worker", _TEXT)
    assert draft.status == "pending_owner_review"
    model = _Model()
    with pytest.raises(TypeError):
        answer_confirmed_ocr(draft, "What is the total?", lambda: True, model, _clock)  # an unreviewed draft is not answerable
    assert model.seen == []


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"confidence": 1.5},
        {"confidence": -0.1},
        {"confidence": float("nan")},
        {"confidence": True},
        {"text": ""},
        {"text": "bad\x00text"},
        {"page": 0},
        {"engine": ""},
    ],
)
def test_a_draft_with_an_impossible_confidence_page_or_text_is_refused(kwargs):
    with pytest.raises(CoreError, match="invalid_request"):
        _draft(**kwargs)


def test_confirming_the_draft_answers_from_the_exact_recognised_text_and_reports_no_correction():
    model = _Model()
    confirmed = review_ocr_draft(_draft(), decision="confirm")
    result = answer_confirmed_ocr(confirmed, "What is the Maple Lantern invoice total?", lambda: True, model, _clock)
    assert model.seen == [_TEXT]
    assert result["status"] == "verified_quotes" and result["quotes"] == [_TEXT]
    assert result["review"] == {"decision": "confirm", "page": 2, "confidence": 0.82, "engine": "local_ocr_worker", "corrected_parts": []}


def test_a_correction_is_the_only_text_the_answer_uses_and_the_answer_names_each_changed_part():
    model = _Model()
    confirmed = review_ocr_draft(_draft(), decision="correct", corrected_text="The Maple Lantern invoice total is 14.72 EUR.")
    result = answer_confirmed_ocr(confirmed, "What is the Maple Lantern invoice total?", lambda: True, model, _clock)
    assert model.seen == ["The Maple Lantern invoice total is 14.72 EUR."]
    assert all("14.27" not in text for text in model.seen)
    assert result["review"]["decision"] == "correct"
    assert result["review"]["corrected_parts"] == [{"recognised": "14.27", "confirmed": "14.72"}]
    assert result["original_sha256"] == hashlib.sha256(b"The Maple Lantern invoice total is 14.72 EUR.").hexdigest()


def test_a_correction_without_corrected_text_or_with_an_unknown_decision_is_refused():
    with pytest.raises(CoreError, match="invalid_request"):
        review_ocr_draft(_draft(), decision="correct")
    with pytest.raises(CoreError, match="invalid_request"):
        review_ocr_draft(_draft(), decision="accept")
    with pytest.raises(CoreError, match="invalid_request"):
        review_ocr_draft(_draft(), decision="confirm", corrected_text="Different text.")


def test_the_answer_is_refused_when_the_owner_authority_is_gone():
    confirmed = review_ocr_draft(_draft(), decision="confirm")
    with pytest.raises(CoreError, match="source_denied"):
        answer_confirmed_ocr(confirmed, "What is the total?", lambda: False, _Model(), _clock)
