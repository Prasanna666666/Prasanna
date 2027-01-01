"""The Mail screen: what Atlas has made ready, waiting for the owner's approval.

One card for each message that needs the owner. A reply is already written by the local model: "Approve" sends exactly the words on the card,
once. A bill gets a calendar reminder to approve. The rest of the
recent mail is a short list underneath. Nothing is sent or saved until the owner presses the button. A held message (blocked or not yet
checked for malware) shows its sender and subject only. Mail text is shown as plain text, so no link or markup in it does anything.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import html
import json
import re
import secrets
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any
from urllib.parse import quote, urlencode

import atlas_calendar_web as calendar_web
from atlas_page_web import _CSS, PAGE_CSS
from atlas_shell import close_shell, open_shell

from atlas_core.mail_attachment_facts import stated_amount

PATH = "/mail"
FILE_PATH = "/mail/file"
DRAFT_POST, SAVE_POST, SEND_POST = "/mail/draft", "/mail/save", "/mail/send"
APPROVE_POST, SKIP_POST, REMIND_POST = "/mail/approve", "/mail/skip", "/mail/remind"
POST_PATHS = frozenset((DRAFT_POST, SAVE_POST, SEND_POST, APPROVE_POST, SKIP_POST, REMIND_POST))
_MOST_CARDS, _MOST_OTHER = 50, 50  # the most one list from the Core holds
MAX_FORM_BYTES = 300_000
NEEDS = {"pay": ("To pay", "money"), "reply": ("To answer", "inbox"), "confirm": ("To confirm", "travel")}
DRAFT_FIELDS = ("draft_id", "to", "cc", "bcc", "subject", "body", "thread_id", "in_reply_to", "references")

MAIL_CSS = """
.sheet{background:var(--surface);border-radius:26px;padding:26px;box-shadow:var(--lift-1);margin-top:18px}.sheet h2{margin:0 0 6px;font-size:1.25rem}
.sheet .body{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55;margin-top:18px}.sheet dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:6px 16px;margin:0}
.sheet dt{color:var(--muted)}.sheet dd{margin:0;overflow-wrap:anywhere}.files{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px;padding:0;list-style:none}
.files a{display:inline-flex;gap:8px;padding:10px 14px;border:1px solid var(--line);border-radius:14px;text-decoration:none;color:inherit}
.acts{display:flex;flex-wrap:wrap;gap:10px;margin-top:18px;align-items:center}.acts form{margin:0}.compose{display:grid;gap:14px}.compose label,.compose input{width:100%}
.compose textarea{min-height:16rem}.held{color:var(--warn,#a05a00)}.queue .kicker{color:var(--accent);font-weight:650}.queue .from{color:var(--muted);margin:0}
.ready{border:1px solid var(--line);border-radius:18px;padding:14px 18px;margin-top:14px}.ready .body{margin-top:8px}.ready small{color:var(--muted)}
.queue details{margin-top:12px}.queue summary{cursor:pointer;color:var(--muted)}.remind{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0}
.queue .acts button,.queue .acts a.btn,.queue .acts .edit>summary{box-sizing:border-box;height:46px;min-height:46px;margin:0;display:inline-flex;align-items:center;justify-content:center;min-width:7.5em;font:inherit;font-weight:650;border-radius:12px;text-decoration:none}
.queue .acts>a.btn,.queue .acts>form:last-of-type:not(.remind) button,.queue .acts .edit>summary{background:transparent;color:var(--accent);border:1px solid var(--line);box-shadow:none;cursor:pointer}
.queue .acts{align-items:flex-start}.queue .edit{margin:0}.queue .edit>summary{list-style:none;padding:0 18px}.queue .edit[open]>summary{margin-bottom:10px}
.other a{display:flex;justify-content:space-between;gap:16px;padding:13px 0;border-top:1px solid var(--line);color:inherit;text-decoration:none}.other a:first-of-type{border-top:0}
.other span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.other time{color:var(--muted);white-space:nowrap}
.sheet.queue{padding:16px 20px;margin-top:12px}.queue h2{font-size:1.05rem;margin:0}.queue .kicker{display:inline-block;margin-right:10px;font-size:.86rem}.queue h2{display:inline}
.queue .from{font-size:.86rem;margin:2px 0 0}.queue details{margin-top:6px}.queue .files{margin-top:8px}.queue .files a{padding:6px 10px}
.queue .ready{padding:10px 14px;margin-top:8px;border-radius:14px}.queue .ready .body{margin-top:4px}.queue .ready dl{margin:6px 0;gap:2px 14px}.queue .acts{margin-top:10px}
@media (max-width:700px){.sheet{padding:18px}}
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


WRITE = _button(DRAFT_POST, "Write a new mail")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_SAID_DAY = re.compile(r"\b(\d{4}-\d\d-\d\d)\b|\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")[a-z]*\.?(?:\s+(\d{4}))?", re.IGNORECASE)


def _due(text: str, sent: str) -> str:
    """The first day the mail names, as a date to check on the reminder; "" when it names none."""
    for found in _SAID_DAY.finditer(text):
        try:
            if found[1]:
                return date.fromisoformat(found[1]).isoformat()
            made = date.fromisoformat(sent[:10])
            day = date(int(found[4] or made.year), _MONTHS.index(found[3].lower()) + 1, int(found[2]))
            return (day.replace(year=day.year + 1) if not found[4] and day < made else day).isoformat()
        except ValueError:
            continue
    return ""


_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
_IBAN_MIN, _IBAN_MAX = 15, 34  # the shortest and longest account number any country issues
_REFERENCE = re.compile(r"\b(?:reference|ref\.|invoice (?:no\.?|number))\s*[:#]?\s*((?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{3,34})", re.IGNORECASE)


def _iban(text: str) -> str:
    """The one account number in the mail that passes its own check digits; "" when there is none, or more than one."""
    found = set()
    for match in _IBAN.finditer(text):
        plain = match[0].replace(" ", "")
        if _IBAN_MIN <= len(plain) <= _IBAN_MAX and int("".join(str(int(c, 36)) for c in plain[4:] + plain[:4])) % 97 == 1:
            found.add(plain)
    return found.pop() if len(found) == 1 else ""


def _to_pay(text: str) -> str:
    """What the owner types into the bank app, as far as the mail states it. Only what is found is shown."""
    amount, account, reference = stated_amount(text, alone=True), _iban(text), _REFERENCE.search(text)
    rows = (("Amount", f"{amount[1] or ''} {amount[0]}".strip() if amount else ""), ("Account", account), ("Reference", reference[1] if reference else ""))
    found = "".join(f"<dt>{label}</dt><dd>{_e(value)}</dd>" for label, value in rows if value)
    check = "<small>Check the account against the invoice before you pay.</small>" if account else ""
    return f"<dl>{found}</dl>{check}" if found else ""


def _seen(payload: Mapping[str, Any]) -> str:
    """A digest of exactly what the card showed, so that approving can never send anything else."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _files(ident: str, message: Mapping[str, Any]) -> str:
    rows = "".join(
        f"<li><a href='{FILE_PATH}?{_e(urlencode({'id': ident, 'part': str(a.get('part'))}))}' download>{_e(a.get('name'))}<small>{int(a.get('size') or 0) // 1024 + 1} KB</small></a></li>"
        for a in ([] if message.get("held") else message.get("attachments") or [])
    )
    return f"<ul class='files'>{rows}</ul>" if rows else ""


def _reply_block(draft: Mapping[str, Any], mail: str, can_send: bool) -> str:
    """The reply as it will go out, with its buttons. A reply with something left open cannot be approved until the owner fills it in."""
    ident = str(draft.get("draft_id"))
    copies = "".join(f" · {label} {_e(', '.join(draft.get(name) or []))}" for label, name in (("Cc", "cc"), ("Bcc", "bcc")) if draft.get(name))
    body = str(draft.get("body") or "")
    left = bool(re.search(r"\[[^\]\n]{1,60}\]", body)) or not body.strip() or not draft.get("to")
    approve = _button(APPROVE_POST, "Approve", draft_id=ident, mail=mail, seen=_seen(_payload(draft))) if can_send and not left else ""
    why = "" if approve else "<small>Fill in what is in brackets first.</small>" if left else "<small>Allow sending for Gmail to approve from here.</small>"
    return (
        f"<div class='ready'><small>Reply ready. Approve sends it · To {_e(', '.join(draft.get('to') or []))}{copies} · {_e(draft.get('subject'))}</small><div class='body'>{_e(body)}</div></div>"
        f"<div class='acts'>{approve}<a class='btn' href='{_e(_link(draft=ident))}'>Edit</a>{_button(SKIP_POST, 'Not now', mail=mail, draft_id=ident)}{why}</div>"
    )


def _action(message: Mapping[str, Any], opened: Mapping[str, Any], draft: Mapping[str, Any] | None, can_send: bool) -> str:
    ident = str(message.get("id"))
    if draft is not None:
        return _reply_block(draft, ident, can_send)
    skip = _button(SKIP_POST, "Not now", mail=ident)
    if message.get("needs") != "pay":
        return f"<div class='acts'><small>The reply is not written yet.</small>{_button(DRAFT_POST, 'Edit', reply_to=ident)}{skip}</div>"
    title = f"Pay: {message.get('subject') or _name(message.get('from'))}"[:100]
    due = _due(f"{message.get('subject')} {opened.get('text')}", str(message.get("date", "")))
    return _reminder(ident, title, due, _to_pay(str(opened.get("text") or "")), skip)


def _reminder(ident: str, title: str, due: str, details: str, skip: str) -> str:
    """The reminder and the same three buttons as a reply. A day is typed only under Edit, or when the mail names none."""

    def form(day: str, label: str) -> str:
        return f"<form class='remind' method='post' action='{REMIND_POST}'>{_hidden(mail=ident, title=title, zone='')}{day}<button type='submit'>{label}</button></form>"

    pick = "<label>Day <input type='date' name='day' required></label>"
    if not due:
        when, buttons = "The mail names no day; choose one and Approve adds", form(pick, "Approve")
    else:
        said = date.fromisoformat(due)
        when = f"Approve adds, for {said.day} {said:%B %Y}"
        buttons = form(_hidden(day=due), "Approve") + f"<details class='edit'><summary>Edit</summary>{form(pick, 'Approve')}</details>"
    ready = (
        f"<div class='ready'><small>Pay this in your bank app. Atlas cannot pay: it has no link to your bank. {when}, a calendar reminder.</small>"
        f"{details}<div class='body'>{_e(title)}</div></div>"
    )
    return f"{ready}<div class='acts'>{buttons}{skip}</div>"


def _card(link: Any, message: Mapping[str, Any], drafts: Mapping[str, Mapping[str, Any]], can_send: bool) -> str:
    ident = str(message.get("id"))
    title = NEEDS.get(str(message.get("needs")), ("Waiting", "inbox"))[0]
    head = (
        f"<span class='kicker'>{title}</span><h2>{_e(message.get('subject') or '(no subject)')}</h2>"
        f"<p class='from'>{_e(_name(message.get('from')))} · {_e(str(message.get('date', ''))[:10])}</p>"
    )
    if message.get("held"):
        return f"<article class='sheet queue'>{head}<p class='held'>{_e(message.get('held'))}. Its text and files stay closed.</p><div class='acts'>{_button(SKIP_POST, 'Not now', mail=ident)}</div></article>"
    opened = link.post("/v1/mail/open", {"id": ident}) or {}
    read = f"<details><summary>Read the mail</summary><div class='body'>{_e(opened.get('text'))}</div></details>"
    draft = drafts.pop(str(opened.get("message_id_header") or "-"), None)
    return f"<article class='sheet queue'>{head}{_files(ident, opened)}{read}{_action(message, opened, draft, can_send)}</article>"


def _drafts(link: Any, listed: Mapping[str, Any]) -> tuple[dict[str, Mapping[str, Any]], list[Mapping[str, Any]]]:
    """The saved drafts: those that answer a message, by that message, and the rest."""
    replies: dict[str, Mapping[str, Any]] = {}
    others: list[Mapping[str, Any]] = []
    for row in (listed.get("drafts") or [])[: _MOST_CARDS * 2]:
        draft = _draft(link, str(row.get("draft_id")))
        if draft is None:
            continue
        answers = str(draft.get("in_reply_to") or "")
        if answers and answers not in replies:
            replies[answers] = draft
        else:
            others.append(draft)
    return replies, others


def _other(link: Any, waiting: list[Mapping[str, Any]]) -> str:
    """The rest of the recent mail, a short list to open from. No search: Chat finds mail."""
    queued = {str(m.get("id")) for m in waiting}
    listed = link.post("/v1/mail/list", {"view": "recent", "limit": _MOST_OTHER}) or {}
    rows = "".join(
        f"<a href='{_e(_link(id=str(m.get('id'))))}'><span><b>{_e(_name(m.get('from')))}</b> · {_e(m.get('subject') or '(no subject)')}"
        f"{' · ' + _e(m.get('held')) if m.get('held') else ''}</span><time>{_e(str(m.get('date', ''))[:10])}{' · files' if m.get('attachments') else ''}</time></a>"
        for m in [m for m in listed.get("messages", []) if str(m.get("id")) not in queued]
    )
    return f"<section class='sheet other' aria-label='Other mail'><h2>Other mail</h2>{rows}</section>" if rows else ""


def _queue(link: Any, notice: str) -> bytes:
    listed = link.post("/v1/mail/list", {"view": "needs_you", "limit": _MOST_CARDS})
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
    saved = link.fetch("/v1/mail/drafts") or {}
    can_send = bool(saved.get("can_send"))
    replies, others = _drafts(link, saved)
    cards = [_card(link, message, replies, can_send) for message in listed.get("messages", [])]
    cards += [
        f"<article class='sheet queue'><span class='kicker'>Your draft</span><h2>{_e(d.get('subject') or '(no subject)')}</h2>{_reply_block(d, '', can_send)}</article>"
        for d in [*others, *replies.values()]
    ]
    more = f" The newest {_MOST_CARDS} are shown." if len(listed.get("messages", [])) >= _MOST_CARDS else ""
    count = f"<p role='status'>{len(cards)} waiting for you.{more}</p>" if cards else "<div class='sheet'><h2>Nothing is waiting for you</h2></div>"
    zone = "<script>for(const f of document.querySelectorAll('input[name=zone]'))f.value=Intl.DateTimeFormat().resolvedOptions().timeZone</script>"
    return _page(said + count + "".join(cards) + _other(link, listed.get("messages", [])) + zone, WRITE)


def _open(link: Any, ident: str) -> bytes:
    message = link.post("/v1/mail/open", {"id": ident})
    if message is None:
        return _page(_note("This message is no longer there.", True) + f"<p><a href='{PATH}'>Back to mail</a></p>", WRITE)
    held = message.get("held")
    files = _files(ident, message)
    body = f"<p class='held'>{_e(held)}. Its text and files stay closed.</p>" if held else f"<div class='body'>{_e(message.get('text'))}</div>"
    replies = (
        ""
        if held
        else _button(DRAFT_POST, "Reply", reply_to=ident) + (_button(DRAFT_POST, "Reply all", reply_to=ident, reply_all="1") if message.get("cc") else "")
    )
    sheet = (
        f"<article class='sheet'><h2>{_e(message.get('subject') or '(no subject)')}</h2><dl><dt>From</dt><dd>{_e(message.get('from'))}</dd>"
        f"<dt>To</dt><dd>{_e(message.get('to'))}</dd><dt>Date</dt><dd>{_e(str(message.get('date', ''))[:10])}</dd></dl>"
        f"{files}{body}<div class='acts'>{replies}<a href='{PATH}'>Back to mail</a></div></article>"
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
    """GET /mail: what waits for approval, one message, or one draft."""

    def one(name: str, limit: int = 200) -> str:
        return (query.get(name) or [""])[0][:limit]

    if link is None or not hasattr(link, "post"):
        return _page(_note("Sign in to the Core to see mail.", True))
    if one("id"):
        return _open(link, one("id"))
    if one("draft"):
        draft = _draft(link, one("draft"))
        return _compose(draft) if draft else _queue(link, "That draft is no longer there.")
    return _queue(link, one("notice"))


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


def _approve(link: Any, form: Mapping[str, str]) -> tuple[bytes | None, str]:
    """Send exactly what the card showed: the approval is for the words on screen, and it is used once."""
    draft = _draft(link, form.get("draft_id", ""))
    if draft is None:
        return _go(notice="That draft is no longer there. Nothing was sent.")
    if _seen(_payload(draft)) != form.get("seen"):
        return _go(notice="The reply changed since you saw it. Nothing was sent; look at it again.")
    key = "mail-" + secrets.token_hex(16)
    asked = link.mail_send(_payload(draft), key)
    if not asked or asked.get("status") != "needs_approval":
        return _go(notice="Not sent. The draft is kept.")
    answer = _send_now(link, str(draft["draft_id"]), str(asked.get("approval_id")), key)
    if answer[1] == _link(notice="Sent.") and form.get("mail"):
        link.post("/v1/mail/dismiss", {"id": form["mail"]})
    return answer


def _skip(link: Any, form: Mapping[str, str]) -> tuple[None, str]:
    if form.get("draft_id"):
        link.post("/v1/mail/drafts/discard", {"draft_id": form["draft_id"]})
    if form.get("mail"):
        link.post("/v1/mail/dismiss", {"id": form["mail"]})
    return _go(notice="Put aside.")


def _remind(link: Any, form: Mapping[str, str]) -> tuple[None, str]:
    """The approved reminder: one calendar entry at nine in the morning of the chosen day, then the message no longer waits."""
    try:
        day = date.fromisoformat(form.get("day", ""))
    except ValueError:
        return _go(notice="Choose a day for the reminder.")
    zone = form.get("zone") or "UTC"
    saved: list[dict[str, Any]] = []

    def act(name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        answer = link.calendar_act(name, payload)
        if answer is not None and str(answer.get("status", "done")) == "done":
            saved.append(answer)
        return answer

    event = {"title": form.get("title", "")[:100], "day": day.isoformat(), "start": "09:00", "end": "09:15", "zone": zone}
    calendar_web.handle(calendar_web.CREATE_PATH, event, link.fetch, act, datetime.now().astimezone())
    if not saved:
        return _go(notice="The reminder was not saved.")
    link.post("/v1/mail/dismiss", {"id": form.get("mail", "")})
    return _go(notice=f"Reminder saved for {day.isoformat()}.")


def post(link: Any, path: str, form: Mapping[str, str]) -> tuple[bytes | None, str]:  # noqa: PLR0911 - one return per button pressed
    """(page, "") to show, or (None, location) to go to."""
    if link is None:
        return _go()
    if path in (APPROVE_POST, SKIP_POST, REMIND_POST):
        return {APPROVE_POST: _approve, SKIP_POST: _skip, REMIND_POST: _remind}[path](link, form)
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
