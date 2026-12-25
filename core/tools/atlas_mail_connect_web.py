"""Connect Gmail from the local website: the owner types their Google client ID into the form, the site starts the sign-in, and the sign-in result goes to the Core's mail session.

The client ID is used only to start that one sign-in. It is not saved, not logged and not shown again after the form is sent.
"""

from __future__ import annotations

from atlas_mail_web import _e, _notice, _page  # the mail pages' own layout and escaping

OWNER = "owner"  # the website has one owner
MAX_CLIENT_ID = 200
REFUSED = "That client ID was refused. Copy it from Google Cloud; it ends in .apps.googleusercontent.com."
STATES = {
    "connected": "Gmail is connected on this computer. Ask for mail in the chat box on Home: tick Also look in my Gmail and type, for example, emails about the boiler.",
    "waiting": "Waiting for Google. Finish the sign-in in the browser tab that opened.",
    "not_connected": "Gmail is not connected on this computer.",
    "unavailable": "Gmail sign-in is not available right now.",
}


DISCONNECTED = (
    "Gmail is disconnected. Atlas dropped the sign-in and its search results. To reconnect, type your client ID again. "
    "To remove the access at Google as well, use your Google Account's security page."
)


def _disconnect_form(label: str) -> str:
    return f"<form method='post' action='/mail/disconnect'><button type='submit'>{label}</button></form>"


def connect_page(connect: object, notice: str = "") -> bytes:
    status = "unavailable" if connect is None else connect.status(OWNER, "gmail", owner_current=lambda: True)  # type: ignore[attr-defined]  # no Core link: the page says so, never a server error
    form = (
        "<form method='post' action='/mail/connect'>"
        "<label style='display:block'>Google client ID <input name='client_id' required size='60' maxlength='200' "
        "style='width:100%;max-width:60ch;box-sizing:border-box' "
        "autocomplete='off' spellcheck='false' placeholder='123456789-abc.apps.googleusercontent.com'></label> "
        f"<button type='submit'>{'Reconnect' if status == 'connected' else 'Connect'} Gmail</button></form>"
    )
    extra = ""
    if status == "connected":
        extra = "<p><a class='btn' href='/home'>Open the Home chat box</a></p>" + _disconnect_form("Disconnect Gmail")
    elif status == "waiting":
        extra = "<p><a href='/mail/connect'>Check again</a></p>" + _disconnect_form("Cancel sign-in and disconnect")
    body = (
        f"<p>{_e(STATES.get(status, STATES['unavailable']))}</p>"
        + _notice(notice)
        + extra
        + form
        + "<p>The client ID is used only for this sign-in. It is not saved.</p>"
    )
    return _page("Connect Gmail", body)


def start(connect: object, form: dict[str, str]) -> tuple[str, str]:
    """Return (Google sign-in address, notice). The address is empty when the sign-in did not start."""
    client_id = form.get("client_id", "").strip()[:MAX_CLIENT_ID]
    if not client_id:
        return "", "Type your Google client ID."
    if connect is None:
        return "", REFUSED
    try:
        url = connect.begin(OWNER, "gmail", client_id, owner_current=lambda: True)  # type: ignore[attr-defined]
    except OSError:
        return "", REFUSED
    return url, ""


def forget_history(connect: object) -> str:
    """UC-027: clear the stored last-check time while Gmail is not connected. Returns the notice for the connections page."""
    if connect is None:
        return "Gmail sign-in is not available right now."
    connect.forget_history(OWNER, "gmail")  # type: ignore[attr-defined]
    return "Cleared the last successful check for Gmail."


def disconnect(connect: object) -> str:
    """Drop the Gmail sign-in, and any sign-in still waiting. Returns the notice for the connect page."""
    if connect is None:
        return "Gmail sign-in is not available right now."
    connect.disconnect(OWNER, "gmail")  # type: ignore[attr-defined]
    return DISCONNECTED
