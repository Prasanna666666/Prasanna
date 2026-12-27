"""The desktop session page (DSK-02, DSK-01): choose app windows, see the session and its steps, pause, resume or stop it.

Only the Core's signed, owner-only session routes are used. The page never clicks or types: a desktop step is asked for in the owner's own
words on Home ("Work through it"), planned by the local model, and runs only after the owner approves that exact step on the Actions page.
"""

from __future__ import annotations

import html
import json
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

ROUTE = "/desktop"
SESSION_POST = "/desktop/session"
CORE_SESSION, CORE_WINDOWS = "/v1/desktop/session", "/v1/desktop/windows"
MINUTES = (5, 15, 60)
STATES = {"off": "Off. Nothing is read or operated.", "on": "On.", "paused": "Paused. You have control; no step runs.", "expired": "Time limit reached. Off."}
OUTCOMES = {
    "done": "done",
    "outside_desktop_session": "not run: the session was not on for that window",
    "window_not_open": "not run: the window was closed",
    "window_not_focused": "not run: the window was not in front",
    "permission_needed": "not run: macOS permission is needed (Accessibility and Automation)",
    "not_on_a_mac": "unavailable: this computer cannot operate apps",
    "query_timed_out": "not run: the computer did not answer in time",
    "unexpected_error": "unknown: it may have partly run. Check the app before trying again",
}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _button(action: str, label: str) -> str:
    return (
        f"<form method='post' action='{SESSION_POST}' class='inline'><input type='hidden' name='action' value='{action}'>"
        f"<button type='submit'>{label}</button></form>"
    )


def _status(status: dict[str, Any]) -> str:
    state = str(status.get("state"))
    left = f" About {status.get('expires_in', 0) // 60 + 1} minute(s) left." if state in ("on", "paused") else ""
    chosen = "".join(f"<li>{_e(row['app'])}: {_e(row['window'])}</li>" for row in status.get("chosen") or [])
    steps = "".join(
        f"<li>{_e(step['action'].removeprefix('desktop.'))} in {_e(step['app'])}: {_e(step['window'])}: "
        f"{_e(OUTCOMES.get(step['outcome'], 'not run: ' + step['outcome'].replace('_', ' ')))}</li>"
        for step in status.get("steps") or []
    )
    controls = {"on": _button("pause", "Pause, I take over"), "paused": _button("resume", "Resume")}.get(state, "")
    controls += _button("stop", "Stop") if state in ("on", "paused") else ""
    ask = (
        "<p>Ask on <a href='/home'>Home</a> with &ldquo;Work through it&rdquo;, then approve each step on <a href='/actions'>Actions</a>.</p>"
        if state == "on"
        else ""
    )
    return (
        f"<section class='card' role='status'><h2>Session</h2><p>{_e(STATES.get(state, state))}{_e(left)}</p>"
        + (f"<ul>{chosen}</ul>" if chosen else "")
        + controls
        + ask
        + "</section>"
        + (f"<section class='card'><h2>Steps and results</h2><ol>{steps}</ol></section>" if steps else "")
    )


def _chooser(windows: dict[str, Any]) -> str:
    if windows.get("error"):
        return f"<p class='card' role='alert'>Open windows cannot be listed: {_e(OUTCOMES.get(windows['error'], windows['error']))}.</p>"
    rows = "".join(
        f"<p><label><input type='checkbox' name='w{index}' value='{_e(json.dumps([row['app'], row['title']]))}'> {_e(row['app'])}: {_e(row['title'])}</label></p>"
        for index, row in enumerate((windows.get("windows") or [])[:50])
    )
    if not rows:
        return "<p class='card'>No app window is open to choose.</p>"
    times = "".join(f"<option value='{minutes * 60}'>{minutes} minutes</option>" for minutes in MINUTES)
    return (
        f"<form method='post' action='{SESSION_POST}' class='card'><h2>Choose up to ten windows</h2><input type='hidden' name='action' value='enable'>{rows}"
        f"<p><label>For <select name='ttl'>{times}</select></label> <button type='submit'>Turn on</button></p></form>"
    )


def page(link: Any, notice: str = "") -> bytes:
    """Render the desktop session page, with an alert when the Core cannot be reached."""
    status = link.fetch(CORE_SESSION) if link is not None else None
    if status is None:
        body = "<p role='alert'>The desktop session is unavailable: the Core is not connected or cannot operate apps.</p>"
    else:
        chooser = _chooser(link.fetch(CORE_WINDOWS) or {}) if status.get("state") in ("off", "expired") else ""
        body = _status(status) + chooser
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas desktop</title><style>"
        + _CSS
        + "</style></head><body>"
        + open_shell("home")
        + "<div class='content-head'><h1>Operate an app</h1><p class='lead'>Only the windows you choose, only while this is on.</p></div>"
        + alert
        + body
        + close_shell()
        + "</body></html>"
    ).encode()


def change(link: Any, form: dict[str, str]) -> str:
    """One session change from the owner's form. Returns the notice; empty when the Core made the change."""
    action = form.get("action", "")
    body: dict[str, Any] = {"action": action}
    if action == "enable":
        try:
            chosen = [json.loads(value) for key, value in sorted(form.items()) if key.startswith("w")]
            body["windows"] = [{"app": str(app), "window": str(window)} for app, window in chosen]
            body["ttl_seconds"] = int(form.get("ttl", ""))
        except (ValueError, TypeError):
            return "That choice was not understood. Nothing changed."
        if not body["windows"]:
            return "Choose at least one window. Nothing changed."
    done = link.post(CORE_SESSION, body) if link is not None else None
    return "" if done is not None else "The Core did not change the session."
