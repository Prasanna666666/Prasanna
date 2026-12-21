"""The mail pages of the local website: search, sort and filter mail (with attachment text), keep drafts, and approve a send.

Everything shown is escaped. A send needs the owner's approval on the page for that exact message, and it happens once.
When no mail source is connected on this computer, the pages say so and nothing else happens.
"""

from __future__ import annotations

import html
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_shell import PLUG, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core import mail_compose as mc
from atlas_core import mail_search as ms
from atlas_core.actions import ActionGateway

SORT_CHOICES = (("date", "Date"), ("sender", "Sender"), ("subject", "Subject"))
MAX_MESSAGE_FIELD = 2000


@dataclass
class MailSite:
    messages: Callable[[], list[dict[str, Any]]]
    index: ms.AttachmentIndex
    drafts: mc.DraftStore
    gateway: ActionGateway
    proposals: dict[str, dict[str, Any]] = field(default_factory=dict)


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
        + "<nav class='pill-row' aria-label='Mail sections'><a href='/mail'>Mail</a><a href='/mail/drafts'>Drafts</a><a href='/'>Documents</a></nav>"
        f"<h1>{_e(title)}</h1>{body}" + close_shell() + "</body></html>"
    ).encode()


NOT_CONNECTED = empty_state(
    "Mail is not connected on this computer", "There is nothing to search yet. Your drafts and approvals still work.", "/mail/drafts", "Open drafts", PLUG
)


def search_page(mail: MailSite | None, params: dict[str, list[str]]) -> bytes:
    def first(key: str, default: str = "") -> str:
        return (params.get(key) or [default])[0][:MAX_MESSAGE_FIELD]

    form = (
        "<form method='get' action='/mail'>"
        f"<label>Search <input type='search' name='q' value='{_e(first('q'))}' size='40'></label> "
        "<label>Sort by <select name='sort'>"
        + "".join(f"<option value='{k}'{' selected' if first('sort', 'date') == k else ''}>{t}</option>" for k, t in SORT_CHOICES)
        + "</select></label> "
        f"<label><input type='checkbox' name='desc' value='1'{' checked' if first('desc', '1') == '1' else ''}> newest or Z first</label><br>"
        f"<label>From <input type='date' name='since' value='{_e(first('since'))}'></label> "
        f"<label>To <input type='date' name='until' value='{_e(first('until'))}'></label> "
        f"<label>Sender contains <input name='sender' value='{_e(first('sender'))}'></label> "
        f"<label><input type='checkbox' name='attachments' value='1'{' checked' if first('attachments') == '1' else ''}> has attachments</label> "
        "<button type='submit'>Search</button></form>"
    )
    if mail is None:
        return _page("Mail", NOT_CONNECTED)
    query = first("q").strip()
    if not query:
        return _page("Mail", form + "<p>Type words to search mail and attachment text. Use quotes for exact phrases and - to leave a word out.</p>")
    try:
        result = ms.run(
            mail.messages(),
            query,
            mail.index,
            sort=first("sort", "date"),
            descending=first("desc", "1") == "1",
            filters=ms.Filters(
                since=first("since") or None,
                until=first("until") or None,
                sender=first("sender") or None,
                with_attachments=first("attachments") == "1",
            ),
        )
    except ms.MailSearchError as error:
        return _page("Mail", form + _notice(f"Search not run: {error.code.replace('_', ' ')}."))
    except OSError:
        return _page("Mail", form + _notice("Mail could not be read on this computer."))
    rows = []
    for hit in result["hits"]:
        where = ", ".join(hit["matched_in"])
        extra = "".join(f"<li><small>{_e(a['attachment'])}: {_e(a['line'])}</small></li>" for a in hit["attachment_hits"])
        rows.append(f"<li><strong>{_e(hit['subject'])}</strong> from {_e(hit['sender'])} on {_e(hit['date'][:10])} <em>({_e(where)})</em><ul>{extra}</ul></li>")
    shown = "".join(rows) or "<li>No messages match.</li>"
    total = f"<p>{result['total']} match(es){', first 200 shown' if result['truncated'] else ''}.</p>"
    skipped = "".join(f"<li>{_e(n['attachment'])}: not searched ({_e(n['reason'].replace('_', ' '))})</li>" for n in result["not_searched"][:50])
    note = f"<h2>Attachments not searched</h2><ul>{skipped}</ul>" if skipped else ""
    return _page("Mail", form + total + f"<ol>{shown}</ol>" + note)


def drafts_page(mail: MailSite | None, notice: str = "", draft_id: str = "") -> bytes:
    if mail is None:
        return _page("Drafts", NOT_CONNECTED + _notice(notice))
    current = mail.drafts.load(draft_id) if draft_id else None
    current = current or {"to": [], "subject": "", "body": ""}
    saved = "".join(
        f"<li><form method='post' action='/mail/propose' style='display:inline'>"
        f"<input type='hidden' name='draft' value='{_e(d)}'><button type='submit'>Review and send {_e(d)}</button></form></li>"
        for d in mail.drafts.ids()
    )
    form = (
        "<form method='post' action='/mail/draft'>"
        f"<input type='hidden' name='id' value='{_e(draft_id)}'>"
        f"<p><label>To (one or more addresses, separated by commas) <input name='to' size='50' value='{_e(', '.join(current['to']))}'></label></p>"
        f"<p><label>Subject <input name='subject' size='60' value='{_e(current['subject'])}'></label></p>"
        f"<p><label>Message<br><textarea name='body'>{_e(current['body'])}</textarea></label></p>"
        "<p><button type='submit'>Save draft</button></p></form>"
    )
    return _page("Drafts", _notice(notice) + form + f"<h2>Saved drafts</h2><ul>{saved or '<li>None yet.</li>'}</ul>")


def save_draft(mail: MailSite | None, form: dict[str, str]) -> str:
    if mail is None:
        return "Mail is not connected on this computer."
    draft_id = (form.get("id") or "").strip() or _new_draft_id()
    to = [a.strip() for a in form.get("to", "").split(",") if a.strip()]
    try:
        mail.drafts.save(draft_id, {"to": to, "subject": form.get("subject", ""), "body": form.get("body", "")})
    except mc.ComposeError as error:
        return f"Draft not saved: {error.code.replace('_', ' ')}."
    return "Draft saved."


def _new_draft_id() -> str:
    import secrets

    return "d" + secrets.token_hex(8)


def propose_page(mail: MailSite | None, draft_id: str) -> bytes:
    if mail is None:
        return _page("Review send", NOT_CONNECTED)
    try:
        proposal = mc.propose_send(mail.gateway, mail.drafts, draft_id)
    except mc.ComposeError as error:
        return _page("Review send", _notice(f"Not ready to send: {error.code.replace('_', ' ')}."))
    mail.proposals[proposal["approval_id"]] = proposal
    message = proposal["exact_message"]
    return _page(
        "Review send",
        "<p>Nothing has been sent. This is exactly what will be sent:</p>"
        f"<dl><dt>To</dt><dd>{_e(', '.join(message['to']))}</dd><dt>Subject</dt><dd>{_e(message['subject'])}</dd></dl>"
        f"<pre style='white-space:pre-wrap'>{_e(message['body'])}</pre>"
        "<form method='post' action='/mail/approve'>"
        f"<input type='hidden' name='approval' value='{_e(proposal['approval_id'])}'>"
        "<button type='submit'>Approve and send this message</button></form>"
        "<p><small>The approval works once. Changing the message needs a new review.</small></p>",
    )


def approve(mail: MailSite | None, approval_id: str) -> str:
    if mail is None:
        return "Mail is not connected on this computer."
    proposal = mail.proposals.pop(approval_id, None)
    if proposal is None:
        return "That approval is not waiting. Review the message again."
    try:
        mc.approve_send(mail.gateway, proposal)
    except mc.ComposeError as error:
        return f"Not sent: {error.code.replace('_', ' ')}."
    return "Sent."
