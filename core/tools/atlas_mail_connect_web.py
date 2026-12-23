"""Connect Gmail from the local website: the owner types their Google client ID into the form, the site starts the sign-in, and the sign-in result goes to the Core's mail session.

The client ID is used only to start that one sign-in. It is not saved, not logged and not shown again after the form is sent.
"""

from __future__ import annotations

from atlas_mail_web import _e, _notice, _page  # the mail pages' own layout and escaping

OWNER = "owner"  # the website has one owner
MAX_CLIENT_ID = 200
REFUSED = "That client ID was refused. Copy it from Google Cloud; it ends in .apps.googleusercontent.com."
STATES = {
    "connected": "Gmail is connected on this computer. You can search it from the Mail pages.",
    "waiting": "Waiting for Google. Finish the sign-in in the browser tab that opened.",
    "not_connected": "Gmail is not connected on this computer.",
    "unavailable": "Gmail sign-in is not available right now.",
}


def connect_page(connect: object, notice: str = "") -> bytes:
    status = "unavailable" if connect is None else connect.status(OWNER, "gmail", owner_current=lambda: True)  # type: ignore[attr-defined]  # no Core link: the page says so, never a server error
    form = (
        "<form method='post' action='/mail/connect'>"
        "<label style='display:block'>Google client ID <input name='client_id' required size='60' maxlength='200' "
        "style='width:100%;max-width:60ch;box-sizing:border-box' "
        "autocomplete='off' spellcheck='false' placeholder='123456789-abc.apps.googleusercontent.com'></label> "
        "<button type='submit'>Connect Gmail</button></form>"
    )
    body = (
        f"<p>{_e(STATES.get(status, STATES['unavailable']))}</p>"
        + _notice(notice)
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
