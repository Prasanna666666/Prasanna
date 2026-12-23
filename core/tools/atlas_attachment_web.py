"""The website's UC-L05 owner review page for recognised attachment text (`/attachments/review`).

Drafts are kept in an owner-session `DraftStore` held in memory only: not encrypted at rest, and gone when the website stops.
The existing encrypted RecordStore holds typed records, not OCR drafts, so reusing it would need a schema change; that is out of
scope here. Confirm and correct go through `atlas_core.attachment_answer`; only the reviewed text is kept for answers.
No Core API route is added: this is the owner page only.
"""

from __future__ import annotations

import html
import secrets
import threading
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.attachment_answer import ConfirmedOcrText, record_ocr_draft, review_ocr_draft
from atlas_core.errors import CoreError

ROUTES = frozenset({"/attachments/review"})
MAX_FORM_BYTES = 32 * 1024  # a 12000-byte corrected text, percent-encoded, plus the other fields


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


class DraftStore:
    """Owner-session drafts. Each draft is pending until the owner confirms or corrects it; only then is it answerable."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._drafts: dict[str, dict[str, Any]] = {}

    def add(self, evidence_id: str, *, page: int, text: str, confidence: float, engine: str) -> str:
        draft = record_ocr_draft(evidence_id, page=page, text=text, confidence=confidence, engine=engine)
        draft_id = secrets.token_hex(8)
        with self._lock:
            self._drafts[draft_id] = {"draft": draft, "confirmed": None}
        return draft_id

    def pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "id": draft_id,
                    "page": entry["draft"].page,
                    "text": entry["draft"].text,
                    "confidence": entry["draft"].confidence,
                    "engine": entry["draft"].engine,
                    "status": entry["draft"].status,
                }
                for draft_id, entry in self._drafts.items()
                if entry["confirmed"] is None
            ]

    def review(self, draft_id: str, decision: str, corrected_text: str | None = None) -> ConfirmedOcrText:
        with self._lock:
            entry = self._drafts.get(draft_id)
            if entry is None or entry["confirmed"] is not None:
                raise CoreError("invalid_request")
            confirmed = review_ocr_draft(entry["draft"], decision=decision, corrected_text=corrected_text)
            entry["confirmed"] = confirmed
            return confirmed

    def confirmed(self, draft_id: str) -> ConfirmedOcrText | None:
        with self._lock:
            entry = self._drafts.get(draft_id)
            return None if entry is None else entry["confirmed"]


def review_post(store: DraftStore, form: dict[str, str]) -> str:
    """Apply one owner decision from the form. Refusals raise CoreError and change nothing."""
    draft_id = form.get("draft_id", "")
    if not draft_id:
        raise CoreError("invalid_request")
    decision = form.get("decision", "")
    if decision == "confirm":
        store.review(draft_id, "confirm", corrected_text=form.get("corrected_text"))  # confirm with text is refused downstream
        return "Recognised text confirmed. It can now be answered from."
    if decision == "correct":
        store.review(draft_id, "correct", corrected_text=form.get("corrected_text", ""))
        return "Corrected text saved. Answers will use the corrected text."
    raise CoreError("invalid_request")


def _row(row: dict[str, Any]) -> str:
    draft_id = _e(row["id"])
    confidence = f"{row['confidence']:.2f}"
    return (
        "<li class='row'>"
        f"<p><strong>Page {_e(row['page'])}</strong> &middot; confidence {_e(confidence)} &middot; engine {_e(row['engine'])}</p>"
        f"<pre class='ocr-text'>{_e(row['text'])}</pre>"
        f"<form method='post' action='/attachments/review' class='inline'>"
        f"<input type='hidden' name='draft_id' value='{draft_id}'>"
        "<input type='hidden' name='decision' value='confirm'>"
        "<button class='btn' type='submit'>Confirm</button></form>"
        f"<form method='post' action='/attachments/review' class='inline'>"
        f"<input type='hidden' name='draft_id' value='{draft_id}'>"
        "<input type='hidden' name='decision' value='correct'>"
        "<label>Corrected text<textarea name='corrected_text' rows='3'></textarea></label>"
        "<button class='btn' type='submit'>Save correction</button></form>"
        "</li>"
    )


def render_review(store: DraftStore, notice: str = "") -> bytes:
    rows = store.pending()
    body = "".join(_row(row) for row in rows) if rows else "<p class='empty'>No recognised text is waiting for review.</p>"
    notice_html = f"<p class='notice' role='status'>{_e(notice)}</p>" if notice else ""
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Review recognised attachment text</title>"
        f"<style>{_CSS}</style></head><body>{open_shell('attachments')}"
        "<h1>Review recognised attachment text</h1>"
        "<p>Check each recognised text against the page. Confirm it as it is, or save a correction. "
        "Answers use only text you have confirmed or corrected.</p>"
        f"{notice_html}<ul class='list'>{body}</ul>{close_shell()}</body></html>"
    )
    return page.encode("utf-8")
