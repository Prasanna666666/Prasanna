"""Connect Gmail from the local website: the owner types their Google client ID into the form, the site starts the sign-in, and the sign-in result goes to the Core's mail session.

The client ID and secret are used for that sign-in. With a Core on this Mac the finished sign-in is kept in the Mac's Keychain, so new mail is read each
morning and Gmail stays connected after a restart; Disconnect removes it. Nothing is written to a file, logged or shown again.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import atlas_cache_box as cache_box  # SEC-06: sealed with the website's Keychain key; no key, no history is read or written
from atlas_mail_web import _e, _notice, _page  # the mail pages' own layout and escaping

from atlas_core.gmail_sign_in import GmailSignIn
from atlas_core.identity import write_durably
from atlas_core.macos import KeychainError, KeychainItems, KeychainSecrets, connector_installation_scope

HISTORY_NAME = "mail-checks"  # the seal's associated data: this file's blob cannot be moved into another file's place
HISTORY_FILE = (
    Path.home() / "Library" / "Application Support" / "Atlas" / "website-mail-checks.sealed.json"
)  # protected Atlas storage, not the Documents folder

OWNER = "owner"  # the website has one owner
MAX_CLIENT_ID = 200
REFUSED = "That client ID was refused. Copy it from Google Cloud; it ends in .apps.googleusercontent.com."
STATES = {
    "connected": "Gmail is connected on this computer. Ask your main Atlas chat about your mail; messages and attachments are retrieved live under their separate permissions.",
    "waiting": "Waiting for Google. Finish the sign-in in the browser tab that opened.",
    "not_connected": "Gmail is not connected on this computer.",
    "unavailable": "Gmail sign-in is not available right now.",
}


DISCONNECTED = (
    "Gmail is disconnected. Atlas dropped the sign-in and its search results. To reconnect, type your client ID again. "
    "To remove the access at Google as well, use your Google Account's security page."
)
REVOKE_NOT_CONFIRMED = "Google did not confirm that the access ended, so it may still be listed there. Remove it on your Google Account's security page."
HISTORY_NOT_CLEARED = (
    "The last successful check could not be cleared: the protected storage on this computer did not accept the change, so it is still recorded."
)


class SealedHistory:
    """The last-check times, sealed (AES-256-GCM) in protected Atlas storage. Reading gives nothing without the key; a save that is not
    durable raises OSError, so a clear is never reported as done when it was not written."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> object:
        """Load the sealed sent-history rows, or None when the file is missing, damaged or locked."""
        return cache_box.load_json(self._path, HISTORY_NAME)  # None when missing, damaged, moved or locked

    def save(self, rows: dict[str, dict[str, str]]) -> None:
        """Seal and save the sent-history rows to the private history file."""
        try:
            sealed = cache_box.seal(HISTORY_NAME, json.dumps(rows).encode()).decode()
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # private to the owner when this folder is first created
            write_durably(self._path, sealed)  # the file itself is created at mode 0600
        except (cache_box.CacheLocked, OSError) as error:
            raise OSError("mail_history_not_cleared") from error


def history_store() -> SealedHistory:
    """Return the sealed history store for mail connections."""
    return SealedHistory(HISTORY_FILE)


def _disconnect_form(label: str) -> str:
    return f"<form method='post' action='/mail/disconnect'><button type='submit'>{label}</button></form>"


def connect_page(connect: object, notice: str = "") -> bytes:
    """Render the mail connection page with its current status and connect form."""
    status = "unavailable" if connect is None else connect.status(OWNER, "gmail", owner_current=lambda: True)  # type: ignore[attr-defined]  # no Core link: the page says so, never a server error
    form = (
        "<form method='post' action='/mail/connect'>"
        "<label style='display:grid;gap:6px;flex:1 0 100%;margin-bottom:12px'>Google client ID <input name='client_id' required size='60' maxlength='200' "
        "style='width:100%;max-width:60ch;box-sizing:border-box' "
        "autocomplete='off' spellcheck='false' placeholder='123456789-abc.apps.googleusercontent.com'></label> "
        "<label style='display:grid;gap:6px;flex:1 0 100%;margin-bottom:12px'>Client secret <input name='client_secret' type='password' size='60' maxlength='200' "
        "style='width:100%;max-width:60ch;box-sizing:border-box' autocomplete='off' spellcheck='false'></label> "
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
        + "<p>Kept only in this Mac’s Keychain. Disconnect removes it.</p>"
    )
    return _page("Connect Gmail", body)


def kept_sign_in(core_data: Path) -> GmailSignIn | None:
    """The Gmail sign-in this website shares with the Core on the same Mac, or None where there is no Keychain."""
    if sys.platform != "darwin":
        return None
    try:
        return GmailSignIn(KeychainSecrets(KeychainItems(None), connector_installation_scope(core_data)))
    except (KeychainError, OSError, ValueError):
        return None


def stay_connected(connect: Any, every: float = 45 * 60) -> None:
    """Keep Gmail connected from the kept sign-in: at the start, and again before each hour of access ends."""

    def keep() -> None:
        while True:
            connect.resume(OWNER, owner_current=lambda: True)
            time.sleep(every)

    threading.Thread(target=keep, daemon=True, name="atlas-gmail").start()


def start(connect: object, form: dict[str, str]) -> tuple[str, str]:
    """Return (Google sign-in address, notice). The address is empty when the sign-in did not start."""
    client_id = form.get("client_id", "").strip()[:MAX_CLIENT_ID]
    if not client_id:
        return "", "Type your Google client ID."
    if connect is None:
        return "", REFUSED
    try:
        secret = form.get("client_secret", "").strip()[:MAX_CLIENT_ID]
        url = connect.begin(OWNER, "gmail", client_id, owner_current=lambda: True, **({"client_secret": secret} if secret else {}))  # type: ignore[attr-defined]
    except OSError:
        return "", REFUSED
    return url, ""


def forget_history(connect: object) -> str:
    """UC-027: clear the stored last-check time while Gmail is not connected. Returns the notice for the connections page."""
    if connect is None:
        return "Gmail sign-in is not available right now."
    try:
        cleared = connect.forget_history(OWNER, "gmail")  # type: ignore[attr-defined]
    except OSError:
        return HISTORY_NOT_CLEARED
    return "Cleared the last successful check for Gmail." if cleared else "The last successful check was not cleared: the Gmail sign-in is connected."


def disconnect(connect: object) -> str:
    """Drop the Gmail sign-in, and any sign-in still waiting. Returns the notice for the connect page."""
    if connect is None:
        return "Gmail sign-in is not available right now."
    cleared, revoked = connect.disconnect_revoking(OWNER, "gmail")  # type: ignore[attr-defined]
    notice = DISCONNECTED if revoked else f"{DISCONNECTED} {REVOKE_NOT_CONFIRMED}"
    return notice if cleared else f"{notice} {HISTORY_NOT_CLEARED}"
