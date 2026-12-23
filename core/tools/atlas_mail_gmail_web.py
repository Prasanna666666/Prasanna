"""Search the owner's connected Gmail from the local website (MAIL-09): a search page, a results list, and a read page.

Every call goes through ProviderMailConnect.find / read, which use the same connection fences as the signed API. The ticket in the link is the session's own single-use selection key; nothing else about the account is shown or stored here.
"""

from __future__ import annotations

from html import escape
from urllib.parse import quote

from atlas_mail_connect_web import OWNER
from atlas_mail_web import _page

PROVIDER = "gmail"
MAX_SHOWN = 20_000  # characters of one message shown on the read page
MAX_RESULTS = 50
FAILED = {
    "mail_connection_unavailable": "Gmail is not connected on this computer. Connect it first.",
    "invalid_mail_search": "Use plain words: no quotation marks or backslashes.",
    "mail_selection_changed": "That search has expired. Search again.",
    "mail_selection_unavailable": "That search has expired. Search again.",
    "mail_preview_unavailable": "This message cannot be shown as text.",
}
FALLBACK = "Gmail could not complete that. Try again."


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _notice_for(error: BaseException) -> str:
    return FAILED.get(str(error), FALLBACK)


def search_page(connect: object, params: dict[str, list[str]]) -> bytes:
    query = (params.get("q") or [""])[0][:200].strip()
    form = (
        "<form method='get' action='/mail/gmail'>"
        f"<label>Search Gmail <input type='search' name='q' value='{_e(query)}' size='40' maxlength='200'></label> "
        "<button type='submit'>Search</button></form>"
    )
    body = form + "<p><a href='/mail/connect'>Gmail connection</a></p>"
    if query:
        try:
            ticket, count, partial = connect.find(OWNER, PROVIDER, query, owner_current=lambda: True)  # type: ignore[attr-defined]
        except (OSError, ValueError) as error:
            body += f"<p role='status'><mark>{_e(_notice_for(error))}</mark></p>"
        else:
            if count == 0:
                body += "<p>No messages match.</p>"
            else:
                items = "".join(
                    f"<li><a href='/mail/gmail/read?ticket={quote(ticket)}&amp;n={n}'>Message {n}</a></li>" for n in range(1, min(count, MAX_RESULTS) + 1)
                )
                body += f"<p>{count} message(s) found.</p><ol>{items}</ol>"
                if partial or count > MAX_RESULTS:
                    body += "<p>There may be more matches than shown. Narrow the search.</p>"
    return _page("Search Gmail", body)


def read_page(connect: object, params: dict[str, list[str]]) -> bytes:
    ticket = (params.get("ticket") or [""])[0][:200]
    try:
        position = int((params.get("n") or ["0"])[0])
    except ValueError:
        position = 0
    if not ticket or not 1 <= position <= MAX_RESULTS:
        return _page(
            "Gmail message", "<p role='status'><mark>That message link is not valid. Search again.</mark></p><p><a href='/mail/gmail'>Back to search</a></p>"
        )
    try:
        item, still_delivering = connect.read(OWNER, PROVIDER, ticket, position, owner_current=lambda: True)  # type: ignore[attr-defined]
    except (OSError, ValueError) as error:
        body = f"<p role='status'><mark>{_e(_notice_for(error))}</mark></p>"
    else:
        if not still_delivering():  # the connection was revoked between retrieval and rendering: show nothing of the message
            body = f"<p role='status'><mark>{_e(FAILED['mail_connection_unavailable'])}</mark></p>"
            return _page("Gmail message", body + "<p><a href='/mail/gmail'>Back to search</a></p>")
        subject = getattr(item, "subject", None)
        text = getattr(item, "text", "") or ""
        if getattr(item, "attachment_only", False) or not text:
            body = "<p>This message has no text to show; it may contain only attachments.</p>"
        else:
            shown = text[:MAX_SHOWN]
            note = "" if len(text) <= MAX_SHOWN else f"<p>Showing the first {MAX_SHOWN} characters.</p>"
            body = (f"<p><strong>{_e(subject)}</strong></p>" if subject else "") + f"<pre>{_e(shown)}</pre>" + note
    return _page("Gmail message", body + "<p><a href='/mail/gmail'>Back to search</a></p>")
