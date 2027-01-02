"""Click and type in desktop apps (DSK-02), only through the Action Gateway and only with the owner's approval for the exact step.

Two actions:
  desktop.click  {"app", "window", "button"}  -> presses the named button in that app's window
  desktop.type   {"app", "window", "text"}    -> types the text into that app's window, which must be the front window (checked first)

Clicking or typing in another app has no reliable undo, so both declare `local_irreversible` (PRD 4.4 category 3): each needs the
owner's approval for its exact payload, once (DECISIONS 21 Dec 2026). Before the step runs, the window is looked up again: if the app
or its window is no longer open, the step is not run and the gateway can safely report it as not performed. The desktop read bridge
(desktop_bridge.py) stays read-only.

The Mac driver runs `osascript` with a fixed script; the app, window, button and text are passed as separate arguments (`on run argv`),
never put into the script, so no owner or page content can change what the script does."""

from __future__ import annotations

import subprocess  # nosec B404 - every call uses a fixed argument list, no shell
from collections.abc import Callable
from typing import Any, Protocol

from .actions import ActionGateway, ActionNotPerformed, ActionSpec
from .desktop_bridge import QUERY_TIMEOUT, DesktopError, DesktopSession, mac_windows

MAX_TEXT_CHARS = 500
MAX_NAME_CHARS = 200

CLICK_SCRIPT = """
on run argv
  set appName to item 1 of argv
  set winName to item 2 of argv
  set btnName to item 3 of argv
  tell application "System Events" to tell process appName
    click button btnName of window winName
  end tell
end run
"""
TYPE_SCRIPT = """
on run argv
  set appName to item 1 of argv
  set winName to item 2 of argv
  set theText to item 3 of argv
  tell application appName to activate
  tell application "System Events"
    tell process appName
      set frontmost to true
      if name of front window is not winName then error "window_not_focused"
      keystroke theText
    end tell
  end tell
end run
"""
# The keystroke goes to the process's focused window, so the approved window is raised and checked as the front window first.
# A check made just before the keystroke still leaves a small race if focus moves in between; that residual is recorded in the audit file.


class DesktopDriver(Protocol):
    """Driver that clicks buttons and types text in desktop applications."""

    def click(self, app: str, window: str, button: str) -> None:
        """Click a button in a window of an application."""
        ...

    def type(self, app: str, window: str, text: str) -> None:
        """Type text into a window of an application."""
        ...


class MacDriver:
    """The real driver, through System Events. It needs the owner's Accessibility permission for Atlas on macOS."""

    def _run(self, script: str, *args: str) -> None:
        try:
            done = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=QUERY_TIMEOUT, check=False)  # noqa: S603, S607 - fixed script, values passed as arguments  # nosec B603 B607 - a fixed system tool and argument list, no shell
        except FileNotFoundError:
            raise DesktopError("not_on_a_mac") from None
        except subprocess.TimeoutExpired:
            raise DesktopError("query_timed_out") from None
        if done.returncode != 0:
            if "window_not_focused" in (done.stderr or ""):
                raise DesktopError("window_not_focused")
            raise DesktopError("permission_needed")

    def click(self, app: str, window: str, button: str) -> None:
        """Click a button in a desktop window by running the click script."""
        self._run(CLICK_SCRIPT, app, window, button)

    def type(self, app: str, window: str, text: str) -> None:
        """Type text into a desktop window by running the type script."""
        self._run(TYPE_SCRIPT, app, window, text)


def _name(payload: dict[str, Any], key: str, limit: int = MAX_NAME_CHARS) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c) < 32 for c in value if c != "\n"):  # noqa: PLR2004 - control characters
        raise ActionNotPerformed(f"bad_{key}")
    return value


def register_desktop_actions(
    gateway: ActionGateway,
    driver: DesktopDriver | None = None,
    lister: Callable[[], list[dict[str, str]]] = mac_windows,
    session: DesktopSession | None = None,
) -> None:
    """Register desktop.click and desktop.type. Each step re-checks that the app's window is still open before it runs.
    With a DSK-01 session, a step only runs while the session is on and the window is one the owner chose."""
    real = driver or MacDriver()

    def _window_open(app: str, window: str) -> None:
        if session is not None and not session.allows(app, window):
            raise ActionNotPerformed("outside_desktop_session")
        try:
            rows = lister()
        except DesktopError as error:
            raise ActionNotPerformed(error.code) from None
        if not any(r.get("app") == app and r.get("title") == window for r in rows):
            raise ActionNotPerformed("window_not_open")

    def _perform(action: str, app: str, window: str, step: Callable[[], None]) -> None:
        """Check the window, run one step, and show the owner the outcome in the session's step log (DSK-02 work and result).
        A refusal before any effect is logged with its code; an unexpected failure is logged as ambiguous and re-raised."""
        try:
            _window_open(app, window)
            try:
                step()
            except DesktopError as error:
                raise ActionNotPerformed(error.code) from None
        except ActionNotPerformed as error:
            if session is not None:
                session.record_step(action, app, window, str(error.args[0]) if error.args else "not_performed")
            raise
        except Exception:  # logged so the owner sees the step may have partly run, then re-raised unchanged
            if session is not None:
                session.record_step(action, app, window, "unexpected_error")
            raise
        if session is not None:
            session.record_step(action, app, window, "done")

    def click(payload: dict[str, Any]) -> dict[str, Any]:
        app, window, button = _name(payload, "app"), _name(payload, "window"), _name(payload, "button")
        _perform("desktop.click", app, window, lambda: real.click(app, window, button))
        return {"done": True, "app": app, "window": window, "button": button}

    def type_text(payload: dict[str, Any]) -> dict[str, Any]:
        app, window = _name(payload, "app"), _name(payload, "window")
        text = _name(payload, "text", MAX_TEXT_CHARS)
        _perform("desktop.type", app, window, lambda: real.type(app, window, text))  # the text is never logged, only its length
        return {"done": True, "app": app, "window": window, "typed_chars": len(text)}

    gateway.register(ActionSpec("desktop.click", frozenset({"local_irreversible"}), click))
    gateway.register(ActionSpec("desktop.type", frozenset({"local_irreversible"}), type_text))


__all__ = ["CLICK_SCRIPT", "MAX_TEXT_CHARS", "TYPE_SCRIPT", "DesktopDriver", "MacDriver", "register_desktop_actions"]
