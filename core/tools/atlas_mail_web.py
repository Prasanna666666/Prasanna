"""The Mail screen: what waits for the owner, the rest of the mail, reading with attachments, writing, drafts and sending.

Every word shown comes from the Core, which reads its checked local copy. A held message (blocked or not yet checked for malware) shows its sender and
subject only. Nothing is sent by writing it: "Review" asks the Core for an approval of exactly this message, the owner sees what will go out, and only
"Send now" approves that one message. Mail text is shown as plain text, so no link or markup in it does anything.
"""

from __future__ import annotations

import base64
import binascii
import html
import secrets
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlencode

from atlas_page_web import _CSS, PAGE_CSS
from atlas_shell import close_shell, open_shell

PATH = "/mail"
FILE_PATH = "/mail/file"
DRAFT_POST, SAVE_POST, SEND_POST = "/mail/draft", "/mail/save", "/mail/send"
POST_PATHS = frozenset((DRAFT_POST, SAVE_POST, SEND_POST))
MAX_FORM_BYTES = 300_000
NEEDS = {"pay": ("To pay", "money"), "reply": ("To answer", "inbox"), "confirm": ("To confirm", "travel")}
DRAFT_FIELDS = ("draft_id", "to", "cc", "bcc", "subject", "body", "thread_id", "in_reply_to", "references")

MAIL_CSS = """
.mail-row{display:grid;grid-template-columns:minmax(0,13em) minmax(0,1fr) auto;gap:2px 16px;align-items:baseline;padding:13px 0;border-top:1px solid var(--line);color:inherit;text-decoration:none}
.mail-row:first-of-type{border-top:0}.mail-row:hover{text-decoration:none;color:var(--accent)}.mail-row b,.mail-row span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mail-row span small{color:var(--muted);margin-left:10px}.mail-row time{color:var(--muted);font-size:.86rem}
.sheet{background:var(--surface);border-radius:26px;padding:26px;box-shadow:var(--lift-1);margin-top:18px}.sheet h2{margin:0 0 6px;font-size:1.25rem}
.sheet .body{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55;margin-top:18px}.sheet dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:6px 16px;margin:0}
.sheet dt{color:var(--muted)}.sheet dd{margin:0;overflow-wrap:anywhere}.files{display:flex;flex-wrap:wrap;gap:10px;margin-top:18px;padding:0;list-style:none}
.files a{display:inline-flex;gap:8px;padding:10px 14px;border:1px solid var(--line);border-radius:14px;text-decoration:none;color:inherit}
.acts{display:flex;flex-wrap:wrap;gap:10px;margin-top:20px;align-items:center}.acts form{margin:0}.compose{display:grid;gap:14px}.compose label,.compose input{width:100%}
.compose textarea{min-height:16rem}.held{color:var(--warn,#a05a00)}.story .who{font-weight:650}.story .subject{overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
@media (max-width:700px){.mail-row{grid-template-columns:minmax(0,1fr) auto}.mail-row span{grid-column:1/-1;white-space:normal}.sheet{padding:18px}}
"""


def _e(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _page(inner: str, action: str = "") -> bytes:
    head = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas Mail</title><style>{_CSS}{PAGE_CSS}{MAIL_CSS}</style></head><body>"
    )
    content = f"<div class='page p-mail'><header class='top'><div><h1>Mail</h1></div>{action}</header>{inner}</div>"
    return (head + open_shell("mail") + content + close_shell() + "</body></html>").encode()


def _note(text: str, alert: bool = False) -> str:
    return f"<p role='{'alert' if alert else 'status'}'>{_e(text)}</p>" if text else ""


def _name(sender: object) -> str:
    return str(sender or "").split("<")[0].strip().strip('"') or str(sender or "")


def _hidden(**values: object) -> str:
    return "".join(f"<input type='hidden' name='{_e(k)}' value='{_e(v)}'>" for k, v in values.items())


def _button(action: str, label: str, **values: object) -> str:
    return f"<form method='post' action='{action}'>{_hidden(**values)}<button type='submit'>{_e(label)}</button></form>"


def _link(**query: str) -> str:
    return f"{PATH}?{urlencode(query)}"


WRITE = _button(DRAFT_POST, "Write")


def _row(message: Mapping[str, Any]) -> str:
    held = message.get("held")
    detail = f"<small class='held'>{_e(held)}</small>" if held else f"<small>{_e(message.get('snippet'))}</small>"
    clip = f" · {len(message['attachments'])} file{'s' if len(message['attachments']) > 1 else ''}" if message.get("attachments") else ""
    return (
        f"<a class='mail-row' href='{_e(_link(id=str(message.get('id'))))}'><b>{_e(_name(message.get('from')))}</b>"
        f"<span>{_e(message.get('subject') or '(no subject)')}{detail}</span><time>{_e(str(message.get('date', ''))[:10])}{clip}</time></a>"
    )


def _needs_card(message: Mapping[str, Any]) -> str:
    title, kind = NEEDS.get(str(message.get("needs")), ("Waiting", "inbox"))
    return (
        f"<a class='tilecard story urgent k-{kind} w4' href='{_e(_link(id=str(message.get('id'))))}'><span class='kicker'>{title}</span>"
        f"<div class='who'>{_e(_name(message.get('from')))}</div><div class='subject'>{_e(message.get('subject'))}</div><small>{_e(str(message.get('date', ''))[:10])}</small></a>"
    )


def _list(link: Any, view: str, query: str, notice: str) -> bytes:
    listed = link.post("/v1/mail/list", {"view": "recent", "limit": 50} | ({"query": query} if query else {}))
    if listed is None:
        return _page(_note("Mail could not be read from the Core just now.", True))
    if listed.get("status") == "off":
        return _page(
            "<div class='sheet'><h2>Mail is not connected</h2><p>Connect Gmail once. Atlas then reads it without asking again.</p><a class='btn' href='/mail/connect'>Connect Gmail</a></div>"
        )
    said = _note(notice)
    if listed.get("scanner") != "running":
        said += _note("The virus scanner is not running, so new mail is held until it has been checked.", True)
    if listed.get("status") == "syncing":
        said += _note(f"Still copying your mail: {listed.get('synced', 0)} of about {listed.get('total', 0)}.")
    needing = ""
    if not query:
        answer = link.post("/v1/mail/list", {"view": "needs_you", "limit": 12}) or {}
        cards = "".join(_needs_card(m) for m in answer.get("messages", []) if not m.get("held"))
        needing = f"<section class='burning' aria-label='Needs you'><h2>Needs you</h2><div class='bento'>{cards}</div></section>" if cards else ""
    search = f"<form method='get' action='{PATH}' role='search'><input type='search' name='q' value='{_e(query)}' aria-label='Search mail' placeholder='Search mail'></form>"
    rows = "".join(_row(m) for m in listed.get("messages", [])) or "<p>Nothing here.</p>"
    drafts = (link.fetch("/v1/mail/drafts") or {}).get("drafts") or []
    kept = "".join(
        f"<a class='mail-row' href='{_e(_link(draft=str(d.get('draft_id'))))}'><b>{_e(', '.join(d.get('to') or []) if isinstance(d.get('to'), list) else d.get('to')) or 'No recipient'}</b>"
        f"<span>{_e(d.get('subject') or '(no subject)')}</span><time>{_e(str(d.get('updated', ''))[:10])}</time></a>"
        for d in drafts
    )
    kept = f"<section class='sheet' aria-label='Drafts'><h2>Drafts</h2>{kept}</section>" if kept else ""
    title = "Found" if query else "Recent"
    return _page(f"{said}{needing}<section class='sheet' aria-label='{title}'><h2>{title}</h2>{search}{rows}</section>{kept}", WRITE)


def _open(link: Any, ident: str) -> bytes:
    message = link.post("/v1/mail/open", {"id": ident})
    if message is None:
        return _page(_note("This message is no longer there.", True) + f"<p><a href='{PATH}'>Back to mail</a></p>", WRITE)
    held = message.get("held")
    files = "".join(
        f"<li><a href='{FILE_PATH}?{_e(urlencode({'id': ident, 'part': str(a.get('part'))}))}' download>{_e(a.get('name'))}<small>{int(a.get('size') or 0) // 1024 + 1} KB</small></a></li>"
        for a in ([] if held else message.get("attachments") or [])
    )
    body = f"<p class='held'>{_e(held)}. Its text and files stay closed.</p>" if held else f"<div class='body'>{_e(message.get('text'))}</div>"
    replies = (
        ""
        if held
        else _button(DRAFT_POST, "Reply", reply_to=ident) + (_button(DRAFT_POST, "Reply all", reply_to=ident, reply_all="1") if message.get("cc") else "")
    )
    sheet = (
        f"<article class='sheet'><h2>{_e(message.get('subject') or '(no subject)')}</h2><dl><dt>From</dt><dd>{_e(message.get('from'))}</dd>"
        f"<dt>To</dt><dd>{_e(message.get('to'))}</dd><dt>Date</dt><dd>{_e(str(message.get('date', ''))[:10])}</dd></dl>"
        f"<ul class='files'>{files}</ul>{body}<div class='acts'>{replies}<a href='{PATH}'>Back to mail</a></div></article>"
    )
    return _page(sheet, WRITE)


def _field(label: str, name: str, value: object) -> str:
    text = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value or "")
    return f"<label>{label}<input name='{name}' value='{_e(text)}' autocomplete='off'></label>"


def _compose(draft: Mapping[str, Any], notice: str = "", alert: bool = False) -> bytes:
    extra = f"<details{' open' if draft.get('cc') or draft.get('bcc') else ''}><summary>Cc and Bcc</summary>{_field('Cc', 'cc', draft.get('cc'))}{_field('Bcc', 'bcc', draft.get('bcc'))}</details>"
    form = (
        f"<form class='sheet compose' method='post' action='{SAVE_POST}'>{_hidden(draft_id=draft.get('draft_id'))}{_field('To', 'to', draft.get('to'))}{extra}"
        f"{_field('Subject', 'subject', draft.get('subject'))}<label>Message<textarea name='body'>{_e(draft.get('body'))}</textarea></label>"
        "<div class='acts'><button type='submit' name='do' value='review'>Review and send</button><button type='submit' name='do' value='save'>Save draft</button>"
        f"<button type='submit' name='do' value='discard'>Discard</button><a href='{PATH}'>Back to mail</a></div></form>"
    )
    return _page(_note(notice, alert) + form)


def _review(shown: Mapping[str, Any], approval: str, key: str) -> bytes:
    rows = "".join(
        f"<dt>{label}</dt><dd>{_e(', '.join(shown.get(name) or []))}</dd>" for label, name in (("To", "to"), ("Cc", "cc"), ("Bcc", "bcc")) if shown.get(name)
    )
    send = _button(SEND_POST, "Send now", draft_id=shown.get("draft_id"), approval_id=approval, key=key)
    return _page(
        f"<article class='sheet'><h2>Send this message?</h2><dl>{rows}<dt>Subject</dt><dd>{_e(shown.get('subject'))}</dd></dl><div class='body'>{_e(shown.get('body'))}</div>"
        f"<div class='acts'>{send}<a href='{_e(_link(draft=str(shown.get('draft_id'))))}'>Change it</a></div></article>"
    )


def _draft(link: Any, draft_id: str) -> dict[str, Any] | None:
    return link.post("/v1/mail/drafts/open", {"draft_id": draft_id})


def page(link: Any, query: Mapping[str, list[str]]) -> bytes:
    """GET /mail: the list, one message, or one draft."""

    def one(name: str, limit: int = 200) -> str:
        return (query.get(name) or [""])[0][:limit]

    if link is None or not hasattr(link, "post"):
        return _page(_note("Sign in to the Core to see mail.", True))
    if one("id"):
        return _open(link, one("id"))
    if one("draft"):
        draft = _draft(link, one("draft"))
        return _compose(draft) if draft else _list(link, "recent", "", "That draft is no longer there.")
    return _list(link, "recent", one("q").strip(), one("notice"))


def attachment(link: Any, query: Mapping[str, list[str]]) -> tuple[bytes, str] | None:
    """One checked file as (bytes, safe file name), or None. The caller sends it as a download, never for display."""
    if link is None:
        return None
    found = link.post("/v1/mail/attachment", {"id": (query.get("id") or [""])[0][:200], "part": (query.get("part") or [""])[0][:20]})
    if not found:
        return None
    try:
        data = base64.b64decode(str(found.get("data_base64", "")), validate=True)
    except (binascii.Error, ValueError):
        return None
    name = "".join(c for c in str(found.get("name", "")) if c.isprintable() and c not in '/\\";').strip(". ") or "attachment"
    return data, quote(name[:150])


def _addresses(text: str) -> list[str]:
    return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]


def _go(**query: str) -> tuple[None, str]:
    return None, _link(**query) if query else PATH


def post(link: Any, path: str, form: Mapping[str, str]) -> tuple[bytes | None, str]:  # noqa: PLR0911 - one return per button pressed
    """(page, "") to show, or (None, location) to go to."""
    if link is None:
        return _go()
    if path == DRAFT_POST:
        body: dict[str, Any] = {"to": [], "cc": [], "bcc": [], "subject": "", "body": ""}
        if form.get("reply_to"):
            body = {"reply_to": form["reply_to"], "reply_all": bool(form.get("reply_all"))}
        draft = link.post("/v1/mail/drafts", body)
        return _go(draft=str(draft["draft_id"])) if draft else _go(notice="The Core did not start a draft.")
    draft_id = form.get("draft_id", "")
    if path == SEND_POST:
        return _send_now(link, draft_id, form.get("approval_id", ""), form.get("key", ""))
    if form.get("do") == "discard":
        gone = link.post("/v1/mail/drafts/discard", {"draft_id": draft_id})
        return _go(notice="Draft discarded." if gone else "The draft was not discarded.")
    saved = link.post(
        "/v1/mail/drafts",
        {"draft_id": draft_id, "subject": form.get("subject", ""), "body": form.get("body", "").replace("\r\n", "\n")}
        | {name: _addresses(form.get(name, "")) for name in ("to", "cc", "bcc")},
    )
    if not saved:  # the words typed stay on the page
        return _compose({**form, "to": _addresses(form.get("to", ""))}, "Not saved. Check that every address is written in full.", True), ""
    if form.get("do") != "review":
        return _compose(saved, "Draft saved."), ""
    return _ask_to_send(link, saved)


def _payload(draft: Mapping[str, Any]) -> dict[str, Any]:
    return {name: draft[name] for name in DRAFT_FIELDS if name in draft}


def _ask_to_send(link: Any, saved: Mapping[str, Any]) -> tuple[bytes, str]:
    if not (link.fetch("/v1/mail/drafts") or {}).get("can_send"):
        return _compose(saved, "Gmail is connected for reading only. Reconnect Gmail and allow sending; your draft is saved.", True), ""
    key = "mail-" + secrets.token_hex(16)
    result = link.mail_send(_payload(saved), key)
    if not result or result.get("status") != "needs_approval":
        return _compose(saved, "This message cannot be sent yet. It needs at least one address, a subject and some words.", True), ""
    return _review(result.get("exact_payload") or {}, str(result.get("approval_id")), key), ""


def _send_now(link: Any, draft_id: str, approval: str, key: str) -> tuple[bytes | None, str]:
    draft = _draft(link, draft_id)
    if draft is None:
        return _go(notice="That draft is no longer there. Nothing was sent.")
    if link.post("/v1/actions/approve", {"approval_id": approval}) is None:
        return _compose(draft, "The approval ran out. Nothing was sent; review it again.", True), ""
    result = link.mail_send(_payload(draft), key, approval)
    if result and result.get("status") == "done":
        return _go(notice="Sent.")
    if result and result.get("status") == "outcome_unknown":
        return _compose(draft, "Gmail did not answer, so it may or may not have gone. Check your Sent folder before sending again.", True), ""
    return _compose(draft, "Not sent. Your draft is kept.", True), ""
