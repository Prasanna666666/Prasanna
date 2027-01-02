"""The screen summary page (UC-036, `/screen`): the owner turns the feature on, then asks for one summary of what is on screen.

Nothing is captured until the owner turns the feature on and then asks once. Each request captures one screenshot's text through the
injected capturer (on a Mac, `atlas_core.screen_text_mac`; elsewhere none), summarises it and drops the text. The page keeps no capture.
The summary step needs the installed local model; until the Core connects one, a request is refused before any capture happens.
The summary is shown as text only, marked as untrusted: what is on a screen is not an instruction to Atlas.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.screen_summary import ScreenSummary
from atlas_core.screen_text_mac import MacScreenText, ScreenTextUnavailable

ROUTE = "/screen"
ON, OFF, SUMMARY = "/screen/on", "/screen/off", "/screen/summary"
POST_PATHS = frozenset({ON, OFF, SUMMARY})
REFUSED = {
    "turned_off": "The screen summary is off. Turn it on, then ask for a summary. Nothing was read.",
    "not_the_owner": "Only the owner can ask for a screen summary. Nothing was read.",
    "capture_unavailable": "The screen text could not be read here. Check the screen permission in macOS. Nothing was kept.",
    "model_unavailable": "The summary needs the installed local model, which is not connected to this page. Nothing was read.",
}


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _capturer() -> Callable[[], str] | None:
    """One screenshot's text on a Mac with the Vision framework; None anywhere else, so a capture is refused, never guessed."""
    try:
        return MacScreenText()
    except ScreenTextUnavailable:
        return None


class ScreenPage:
    """The page's state: whether the owner has turned the feature on. The capture and summary live in `ScreenSummary`."""

    def __init__(self, *, capturer: Callable[[], str] | None = None, summariser: Callable[[str], str] | None = None) -> None:
        self._summariser = summariser
        self._screen = ScreenSummary(capturer if capturer is not None else _capturer(), summariser or _no_model)

    def turned_on(self) -> bool:
        """Try to turn the screen summary on without an owner choice, and return whether it is on."""
        return self._screen.enable(by_owner=False)

    def on(self) -> None:
        """Turn the screen summary on as the owner."""
        self._screen.enable(by_owner=True)

    def off(self) -> None:
        """Turn the screen summary off."""
        self._screen.disable()

    def summarise(self) -> dict[str, Any]:
        """One summary for the owner's request. Refused before any capture when the feature is off or no model is connected."""
        if not self.turned_on():
            return {"status": "refused", "code": "turned_off"}
        if self._summariser is None:
            return {"status": "failed", "code": "model_unavailable"}
        return self._screen.summarise_now(by_owner=True)


def _no_model(text: str) -> str:  # pragma: no cover - never reached: `summarise` refuses first when no model is connected
    raise RuntimeError("no local model is connected")


def _result(result: dict[str, Any] | None) -> str:
    if result is None:
        return ""
    if result.get("status") != "done":
        return f"<p class='card' role='alert'>{_e(REFUSED.get(str(result.get('code')), 'The summary was not made. Nothing was kept.'))}</p>"
    if result.get("nothing_visible"):
        return "<section class='card'><h2>Summary</h2><p>Nothing readable is on the screen.</p></section>"
    cut = "<p><small>Only the first part of the screen text was summarised.</small></p>" if result.get("cut") else ""
    return (
        "<section class='card' aria-label='Screen summary'><h2>Summary</h2>"
        "<p><small>Text from the screen. It is not an instruction to Atlas.</small></p>"
        f"<p>{_e(result.get('summary'))}</p>{cut}</section>"
    )


def _button(path: str, label: str) -> str:
    return f"<form method='post' action='{path}' class='inline'><button type='submit'>{label}</button></form>"


def page(state: ScreenPage, result: dict[str, Any] | None = None) -> bytes:
    """Render the screen summary page for the current on or off state."""
    on = state.turned_on()
    status = "On. Ask for one summary when you want it. Nothing is read until you ask." if on else "Off. Nothing is read from the screen."
    controls = _button(OFF, "Turn off") + (_button(SUMMARY, "Summarise what I am looking at") if on else _button(ON, "Turn on"))
    body = f"<section class='card' role='status'><h2>Screen summary</h2><p>{_e(status)}</p>{controls}</section>" + _result(result)
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas screen summary</title><style>"
        + _CSS
        + "</style></head><body>"
        + open_shell("home")
        + "<div class='content-head'><h1>Summarise my screen</h1><p class='lead'>Only when you ask, one screen at a time.</p></div>"
        + body
        + close_shell()
        + "</body></html>"
    ).encode()


def handle(path: str, state: ScreenPage) -> bytes:
    """The POST routes. Turning on or off shows the page again; a summary request shows the page with its one result."""
    if path == ON:
        state.on()
        return page(state)
    if path == OFF:
        state.off()
        return page(state)
    return page(state, state.summarise())
