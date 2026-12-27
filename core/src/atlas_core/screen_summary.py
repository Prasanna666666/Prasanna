"""Summarise what the owner is looking at (UC-036), only when the owner explicitly asks, with no continuous screen capture.

* **Explicit, one shot.** `summarise_now(by_owner=True)` captures once through the injected capturer and returns. There is no timer,
  thread, loop or schedule here, and a call that is not the owner's own (`by_owner=False`) captures nothing.
* **Off by default.** Nothing can capture until the owner turns the feature on (`enable`), and turning it off stops any further capture.
* **Nothing kept.** The captured text is passed to the summariser and dropped; only the summary is returned, marked untrusted (what is
  on a screen is not the owner's instruction). Captured text over the limit is cut, and the result says so.
* **Plain failures.** No capturer (no desktop or no Screen Recording permission) is `capture_unavailable`; nothing is guessed."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

MAX_CAPTURE_CHARS = 20_000

Capturer = Callable[[], str]  # one capture of the visible screen's text (OCR or accessibility text), done by the owner's desktop
Summariser = Callable[[str], str]


class ScreenSummary:
    """Summarises the owner's screen on request, using a capturer and a summariser, only while enabled."""

    def __init__(self, capturer: Capturer | None, summariser: Summariser) -> None:
        self._capturer, self._summariser = capturer, summariser
        self._enabled = False
        self._lock = threading.Lock()
        self.captures = 0  # how many captures were ever taken (for the owner's view and for tests)

    def enable(self, *, by_owner: bool) -> bool:
        """Enable screen summaries when the owner asks for it, and return whether they are now enabled."""
        with self._lock:
            if by_owner:
                self._enabled = True
            return self._enabled

    def disable(self) -> None:
        """Disable screen summaries."""
        with self._lock:
            self._enabled = False

    def summarise_now(self, *, by_owner: bool) -> dict[str, Any]:
        """Summarise the screen now, refusing unless the request comes from the owner."""
        with self._lock:
            if not by_owner:
                return {"status": "refused", "code": "not_the_owner"}
            if not self._enabled:
                return {"status": "refused", "code": "turned_off"}
            capturer = self._capturer
        if capturer is None:
            return {"status": "failed", "code": "capture_unavailable"}
        try:
            text = capturer()
        except Exception:  # noqa: BLE001 - a capture failure is reported by code only
            return {"status": "failed", "code": "capture_unavailable"}
        with self._lock:
            self.captures += 1
        if not isinstance(text, str) or not text.strip():
            return {"status": "done", "summary": "", "untrusted": True, "nothing_visible": True}
        cut = len(text) > MAX_CAPTURE_CHARS
        summary = self._summariser(text[:MAX_CAPTURE_CHARS])
        del text
        return {"status": "done", "summary": summary, "untrusted": True, **({"cut": True} if cut else {})}


__all__ = ["MAX_CAPTURE_CHARS", "ScreenSummary"]
