"""Speech input (PRD §4.9, PRD-4-21): an on-device recogniser, a transcript the owner reviews before it is used, and a typed fallback.

* **On-device only.** A recogniser must declare `on_device = True`; any other is refused (`not_on_device`). There is no cloud fallback.
* **Reviewed before use.** What the recogniser heard is a draft (`needs_review`) with its uncertain segments marked. Nothing is asked, sent
  or acted on from a draft: only `review` (the owner accepts or corrects the text) gives a usable request, labelled `speech_reviewed`.
* **Typed fallback.** No recogniser, a failed or empty recognition, audio or a transcript over the limit gives `type_instead` with a code; the owner
  types the request and it is used as `typed`.
* **The audio is never kept.** A draft holds the text and segment confidences only; a used or discarded draft is removed."""

from __future__ import annotations

import re
import secrets
import threading
from collections.abc import Callable
from time import monotonic
from typing import Any, Protocol

from .errors import CoreError

MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_TEXT_CHARS = 2000
UNCERTAIN_BELOW = 0.7
GUESS_BELOW = 0.5  # UC-013: an uncertain segment matters if it is this unsure, or holds a number, date or amount
_DAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_MATTERS = re.compile(r"[0-9€£$₹¥%]|\b(?:" + _DAYS + "|" + _MONTHS + r")\b", re.IGNORECASE)  # numbers, amounts, and the days and months a date turns on
MAX_DRAFTS = 20
DRAFT_SECONDS = 15 * 60


class Recogniser(Protocol):
    """The speech recogniser interface: whether it runs on the device, and how it transcribes audio."""

    on_device: bool

    def transcribe(self, audio: bytes) -> list[dict[str, Any]]:
        """Segments in order, each {"text": str, "confidence": float 0..1}."""
        ...


def _clean(text: Any) -> str:
    if not isinstance(text, str):
        raise CoreError("invalid_request")
    text = " ".join(text.split())
    if not text or len(text) > MAX_TEXT_CHARS:
        raise CoreError("invalid_request")
    return text


def _listen_refusal(recogniser: Recogniser | None, audio: bytes) -> dict[str, Any] | None:
    """Return the type-instead answer when audio cannot be recognised on this device, else None."""
    if recogniser is None:
        return {"status": "type_instead", "code": "recogniser_unavailable"}
    if getattr(recogniser, "on_device", False) is not True:
        return {"status": "type_instead", "code": "not_on_device"}
    if not isinstance(audio, bytes) or not audio or len(audio) > MAX_AUDIO_BYTES:
        return {"status": "type_instead", "code": "audio_too_long" if isinstance(audio, bytes) and audio else "no_audio"}
    return None


def _transcript_refusal(text: str) -> dict[str, Any]:
    # PRD-Q09: never cut. No draft is kept, so none of an over-long transcript can be used; the whole text is shown back.
    return {"status": "type_instead", "code": "transcript_too_long" if text else "nothing_heard", **({"text": text} if text else {})}


def _uncertain_segments(segments: list[dict[str, Any]]) -> tuple[list[int], list[int]]:
    """Indexes of segments to show as uncertain, and of those that must be confirmed before use."""
    uncertain = [i for i, s in enumerate(segments) if s["confidence"] < UNCERTAIN_BELOW]
    confirm = [i for i in uncertain if segments[i]["confidence"] < GUESS_BELOW or _MATTERS.search(segments[i]["text"])]
    return uncertain, confirm


class SpeechInput:
    """Turns the owner's speech into text drafts, using a recogniser and expiring drafts after a time."""

    def __init__(self, recogniser: Recogniser | None = None, *, clock: Callable[[], float] = monotonic) -> None:
        self._recogniser, self._clock = recogniser, clock
        self._drafts: dict[str, tuple[str, bool, float]] = {}  # text, confirmation required, expiry
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        """Only report a locally available recogniser; the owner still grants OS permissions on use."""
        return self._recogniser is not None and getattr(self._recogniser, "on_device", False) is True

    def _expire(self) -> None:
        for draft_id, entry in tuple(self._drafts.items()):
            if entry[2] <= self._clock():
                del self._drafts[draft_id]

    def _keep_draft(self, text: str, confirm: list[int]) -> str:
        """Store a draft for review and return its id; the oldest drafts make room for it."""
        draft_id = secrets.token_urlsafe(12)
        with self._lock:
            self._expire()
            while len(self._drafts) >= MAX_DRAFTS:
                self._drafts.pop(next(iter(self._drafts)))
            self._drafts[draft_id] = (text, bool(confirm), self._clock() + DRAFT_SECONDS)
        return draft_id

    def listen(self, audio: bytes) -> dict[str, Any]:
        """Recognise audio into a draft for review, or say to type instead."""
        recogniser = self._recogniser
        refusal = _listen_refusal(recogniser, audio)
        if refusal is not None or recogniser is None:
            return refusal or {"status": "type_instead", "code": "recogniser_unavailable"}
        try:
            raw = recogniser.transcribe(audio)
            segments: list[dict[str, Any]] = [{"text": " ".join(str(s["text"]).split()), "confidence": float(s["confidence"])} for s in raw]
        except Exception:  # noqa: BLE001 - any recogniser failure falls back to typing; its message is never shown
            return {"status": "type_instead", "code": "recognition_failed"}
        segments = [s for s in segments if s["text"] and 0.0 <= s["confidence"] <= 1.0]
        text = " ".join(s["text"] for s in segments)
        if not text or len(text) > MAX_TEXT_CHARS:
            return _transcript_refusal(text)
        uncertain, confirm = _uncertain_segments(segments)
        draft_id = self._keep_draft(text, confirm)
        return {"status": "needs_review", "draft_id": draft_id, "text": text, "segments": segments, "uncertain": uncertain, "confirm": confirm}

    def review(self, draft_id: str, text: str | None = None, *, confirmed: bool = False) -> dict[str, Any]:
        """The owner accepts the draft as heard (text None) or corrects it. Only this makes it usable; the draft is then removed.
        UC-013: accepting as heard needs `confirmed=True` only when an uncertain part matters (a number, date or amount, or a guess);
        otherwise the shown transcript is accepted in one step. A refused acceptance keeps the draft."""
        with self._lock:
            self._expire()
            entry = self._drafts.get(draft_id)
            if entry is None:
                raise CoreError("not_found")
            heard, must_confirm, _ = entry
            final = heard if text is None else _clean(text)  # a refused correction raises here and keeps the draft
            if final == heard and must_confirm and not confirmed:
                raise CoreError("conflict")
            del self._drafts[draft_id]
        return {"text": final, "source": "speech_reviewed", "corrected": final != heard}

    def discard(self, draft_id: str) -> bool:
        """Discard a speech draft by its identifier, returning whether it existed."""
        with self._lock:
            self._expire()
            return self._drafts.pop(draft_id, None) is not None

    def pending(self) -> int:
        """Return how many speech drafts are pending, after expiring old ones."""
        with self._lock:
            self._expire()
            return len(self._drafts)


def typed(text: str) -> dict[str, Any]:
    """The typed fallback: always available, used as the owner wrote it."""
    return {"text": _clean(text), "source": "typed", "corrected": False}


def usable(request: dict[str, Any]) -> str:
    """The text of a request that may be acted on. A draft that was never reviewed is refused."""
    if request.get("source") not in {"speech_reviewed", "typed"}:
        raise CoreError("conflict")  # an unreviewed transcript is never acted on
    return _clean(request.get("text"))


__all__ = ["GUESS_BELOW", "MAX_AUDIO_BYTES", "MAX_TEXT_CHARS", "UNCERTAIN_BELOW", "Recogniser", "SpeechInput", "typed", "usable"]
