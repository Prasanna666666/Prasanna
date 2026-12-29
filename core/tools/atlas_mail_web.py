"""The local website's encrypted mail-draft pages. Mail retrieval and attachment reading are handled only by the Core live provider path.

Everything shown is escaped. Sending is unavailable unless an explicitly approved sender is installed; the normal website has no sender.
"""

from __future__ import annotations

import hashlib
import html
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_shell import PLUG, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core import mail_compose as mc
from atlas_core.actions import ActionGateway, IdempotencyFile
from atlas_core.macos import KeychainItems

SORT_CHOICES = (("date", "Date"), ("sender", "Sender"), ("subject", "Subject"))
ORDER_CHOICES = (("desc", "Descending (newest, Z first)"), ("asc", "Ascending (oldest, A first)"))
MAX_MESSAGE_FIELD = 2000
PREVIEW_LINES = 200
DRAFTS_KEY_NAME = "website-drafts"  # the Keychain item for the drafts key, separate from every other store's
SENDER: mc.Sender | None = None  # MAIL-06: no permitted way to send exists (the Gmail sign-in is read only), so sending is unavailable
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


@dataclass
class MailSite:
    """Encrypted draft storage and the optional, separately approved send gateway."""

    drafts: mc.DraftStore
    gateway: ActionGateway | None  # None: no way to send, so drafts are only kept
    proposals: dict[str, dict[str, Any]] = field(default_factory=dict)


def drafts_only(root: Path, items: KeychainItems | None = None, sender: mc.Sender | None = None) -> MailSite:
    """MAIL-05 / MAIL-06: encrypted drafts with their own Keychain key; no mail source and no attachment text. Only with a permitted sender is
    there an approval gateway: each send is approved for its exact message and journalled, so a restart never sends a draft a second time."""
    key = bytes.fromhex((items or KeychainItems()).secret(DRAFTS_KEY_NAME))
    drafts = mc.DraftStore(root, key)
    gateway = None
    if sender is not None:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        gateway = ActionGateway(idempotency=IdempotencyFile(root / "sends.journal"))
        mc.register_send(gateway, sender)
    return MailSite(drafts=drafts, gateway=gateway)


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
        + f"<h1>{_e(title)}</h1><nav class='pill-row' aria-label='Mail sections'><a href='/mail'>Mail</a><a href='/mail/drafts'>Drafts</a></nav>{body}"
        + close_shell()
        + "</body></html>"
    ).encode()


NO_SENDER = "Sending is unavailable. Atlas cannot send from this website. Drafts are kept here; the Gmail connection can only read."


NOT_CONNECTED = empty_state(
    "Mail is not connected on this computer", "There is nothing to search yet. Your drafts and approvals still work.", "/mail/drafts", "Open drafts", PLUG
)


MAIL_PAGE_NOT_CONNECTED = (
    empty_state(
        "Mail is not connected on this computer",
        "Connect Gmail to ask for mail in the Home chat box. Your drafts and approvals still work.",
        "/mail/connect",
        "Connect Gmail",
        PLUG,
    )
    + "<p><a href='/mail/drafts'>Open drafts</a></p>"
)


def _invalidate(mail: MailSite, draft_id: str) -> None:
    """A changed or deleted draft cannot be sent with an approval reviewed before the change."""
    if mail.gateway is None:
        return  # nothing can have been proposed
    for approval_id, proposal in list(mail.proposals.items()):
        if proposal.get("draft_id") == draft_id:
            mail.proposals.pop(approval_id, None)
            mail.gateway.decline(approval_id, by_owner=True)


def delete_draft(mail: MailSite | None, draft_id: str) -> str:
    """Delete a saved draft and return a notice."""
    if mail is None:
        return "Mail is not connected on this computer."
    try:
        removed = mail.drafts.delete(draft_id[:80])
    except (mc.ComposeError, OSError):
        return "Draft not deleted."
    _invalidate(mail, draft_id[:80])
    return "Draft deleted." if removed else "No such draft."


def drafts_page(mail: MailSite | None, notice: str = "", draft_id: str = "") -> bytes:
    """Render the drafts page, optionally with a notice or a selected draft."""
    if mail is None:
        return _page("Drafts", NOT_CONNECTED + _notice(notice))
    current = mail.drafts.load(draft_id) if draft_id else None
    current = current or {"to": [], "subject": "", "body": ""}
    saved = "".join(_draft_row(mail, d) for d in mail.drafts.ids())
    form = (
        "<form method='post' action='/mail/draft'>"
        f"<input type='hidden' name='id' value='{_e(draft_id)}'>"
        f"<p><label>To (one or more addresses, separated by commas) <input name='to' size='50' value='{_e(', '.join(current['to']))}'></label></p>"
        f"<p><label>Subject <input name='subject' size='60' value='{_e(current['subject'])}'></label></p>"
        f"<p><label>Message<br><textarea name='body'>{_e(current['body'])}</textarea></label></p>"
        "<p><button type='submit'>Save draft</button></p></form>"
    )
    cannot_send = f"<p>{_e(NO_SENDER)}</p>" if mail.gateway is None else ""
    return _page("Drafts", _notice(notice) + cannot_send + form + f"<h2>Saved drafts</h2><ul>{saved or '<li>None yet.</li>'}</ul>")


def _draft_row(mail: MailSite, draft_id: str) -> str:
    """One saved draft: its subject and recipients, with open, review-and-send and delete. An unreadable draft is shown as such."""
    draft = mail.drafts.load(draft_id)
    if draft is None:
        return f"<li>Unreadable draft ({_e(draft_id)}).</li>"
    label = f"{draft['subject'] or '(no subject)'} to {', '.join(draft['to']) or '(no recipient)'}"
    review = (
        "<form method='post' action='/mail/propose' style='display:inline'>"
        f"<input type='hidden' name='draft' value='{_e(draft_id)}'><button type='submit'>Review and send {_e(draft_id)}</button></form> "
        if mail.gateway is not None
        else ""
    )
    return (
        f"<li><strong>{_e(label)}</strong> "
        f"<a href='/mail/drafts?{_e(urlencode({'id': draft_id}))}'>Open</a> "
        f"{review}"
        "<form method='post' action='/mail/draft/delete' style='display:inline'>"
        f"<input type='hidden' name='id' value='{_e(draft_id)}'><button type='submit'>Delete</button></form></li>"
    )


def save_draft(mail: MailSite | None, form: dict[str, str]) -> str:
    """Save a draft from the form and return a notice."""
    if mail is None:
        return "Mail is not connected on this computer."
    draft_id = (form.get("id") or "").strip() or _new_draft_id()
    to = [a.strip() for a in form.get("to", "").split(",") if a.strip()]
    try:
        mail.drafts.save(draft_id, {"to": to, "subject": form.get("subject", ""), "body": form.get("body", "")})
    except mc.ComposeError as error:
        return f"Draft not saved: {error.code.replace('_', ' ')}."
    _invalidate(mail, draft_id)  # an edit makes every earlier review of this draft stale
    return "Draft saved."


def _new_draft_id() -> str:
    import secrets

    return "d" + secrets.token_hex(8)


def propose_page(mail: MailSite | None, draft_id: str) -> bytes:
    """Render the review page for sending a draft."""
    if mail is None:
        return _page("Review send", NOT_CONNECTED)
    if mail.gateway is None:
        return _page("Review send", _notice(f"Not sent. {NO_SENDER}"))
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
    """Approve a pending send and return a notice about the result."""
    if mail is None or mail.gateway is None:
        return "Mail is not connected on this computer." if mail is None else f"Not sent. {NO_SENDER}"
    proposal = mail.proposals.pop(approval_id, None)
    if proposal is None:
        return "That approval is not waiting. Review the message again."
    current = mail.drafts.load(str(proposal.get("draft_id") or ""))
    if current is None or {"to": current["to"], "subject": current["subject"], "body": current["body"]} != proposal["exact_message"]:
        mail.gateway.decline(approval_id, by_owner=True)  # the draft changed or is gone: the reviewed text is never sent
        return "Not sent: the draft changed after it was reviewed. Review it again."
    try:
        mc.approve_send(mail.gateway, proposal)
    except mc.ComposeError as error:
        if error.code == "outcome_unknown":
            return "The outcome is unknown: the message may have been sent. Check your sent mail before trying again."
        return f"Not sent: {error.code.replace('_', ' ')}."
    return "Sent."
