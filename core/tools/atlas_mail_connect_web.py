"""The website's thin Gmail connection screen.

The Core owns the only Gmail session, OAuth state, Keychain credentials and
provider connector. This module only renders the Core's status and forwards
Connect or Disconnect to its signed API; it never searches or reads mail.
"""

from __future__ import annotations

import html
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _notice(text: str) -> str:
    return f"<p role='status'><mark>{_e(text)}</mark></p>" if text else ""


def _page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_e(title)}</title><style>"
        + _CSS
        + "</style></head><body>"
        + open_shell("mail")
        + f"<main><h1>{_e(title)}</h1>{body}</main>"
        + close_shell()
        + "</body></html>"
    ).encode()


def status(core_link: Any) -> dict[str, Any] | None:
    """Read the single Core-owned Gmail connection state."""
    if core_link is None:
        return None
    result = core_link.mail("status", {})
    return result if isinstance(result, dict) else None


def connect_page(core_link: Any, notice: str = "") -> bytes:
    """Show the Core-owned Gmail state and a one-click sign-in action."""
    current = status(core_link)
    state = str(current.get("status", "unavailable")) if current else "unavailable"
    words = {
        "connected": "Gmail is connected. The Home chat and shared pages retrieve messages and safety-checked attachments live under their separate permissions.",
        "waiting": "Waiting for Google. Finish the sign-in in the browser tab that opened.",
        "not_connected": "Gmail is not connected on this computer.",
        "not_configured": "Gmail is not configured in the Core. The owner must install the approved Gmail client configuration first.",
        "unavailable": "The Core is not connected, so Gmail cannot be managed here.",
    }
    if state == "connected":
        account = current.get("account")
        last = current.get("last_check")
        detail = f"<p>Account: <strong>{_e(account)}</strong></p>" if account else ""
        detail += f"<p>Last successful check: {_e(last)}</p>" if last else ""
        actions = "<p><a class='btn' href='/home'>Open Home chat</a></p><form method='post' action='/mail/disconnect'><button type='submit'>Disconnect Gmail</button></form>"
    elif state == "waiting":
        detail, actions = (
            "",
            "<p><a href='/mail/connect'>Check again</a></p><form method='post' action='/mail/disconnect'><button type='submit'>Cancel sign-in</button></form>",
        )
    elif state == "not_connected":
        detail, actions = "", "<form method='post' action='/mail/connect'><button type='submit'>Connect Gmail</button></form>"
    else:
        detail, actions = "", ""
    body = f"<p>{_e(words.get(state, words['unavailable']))}</p>" + _notice(notice) + detail + actions
    return _page("Gmail connection", body)


def start(core_link: Any, _form: dict[str, str] | None = None) -> tuple[str, str]:
    """Start the Core's approved OAuth attempt and return its provider URL."""
    if core_link is None:
        return "", "The Core is not connected."
    result = core_link.mail("begin", {})
    url = result.get("authorization_url") if isinstance(result, dict) else None
    if isinstance(url, str) and url.startswith("https://accounts.google.com/"):
        return url, ""
    return "", "The Core could not start Gmail sign-in. Check the connection and try again."


def disconnect(core_link: Any) -> str:
    """Disconnect the single Core-owned Gmail session."""
    if core_link is None:
        return "The Core is not connected, so Gmail could not be disconnected."
    result = core_link.mail("disconnect", {})
    if isinstance(result, dict) and result.get("status") == "not_connected":
        return "Gmail was disconnected from Atlas."
    return "The Core did not confirm the Gmail disconnect. Check Connections before relying on the status."
