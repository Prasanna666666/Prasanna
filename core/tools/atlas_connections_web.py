"""The Connections page (CON-01, UC-027): one card for each service and each paired device, with its state as the Core reports it now, what it may
read, what it may change, when it last answered, and the owner's own controls: connect, check, relink, disconnect and revoke.

Nothing here connects by itself. Connecting needs an address, a token and at least one scope the owner ticked (none is ticked beforehand); the token
goes straight to the Core's secret store and is never shown again. After each step the page reads the state again and shows a receipt of what the
Core answered, so it never claims more than the Core confirmed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

ROUTE = "/connections"
CONNECT, CHECK, DISCONNECT = "/connections/connect", "/connections/check", "/connections/disconnect"
GMAIL_DISCONNECT, GMAIL_FORGET = "/connections/gmail-disconnect", "/connections/gmail-forget"
GMAIL_CORE_DISCONNECT = "/connections/gmail-core-disconnect"  # UC-027: the Core's own Gmail sign-in only
REVOKE_DEVICE, PAIR = "/connections/revoke-device", "/connections/pair"
ADAPTER_DECLARE, ADAPTER_VERIFY = "/connections/adapter-declare", "/connections/adapter-verify"  # CON-01: owner-registered MCP adapters
ADAPTER_APPROVE, ADAPTER_INSTALL = "/connections/adapter-approve", "/connections/adapter-install"
POST_PATHS = frozenset(
    {
        CONNECT, CHECK, DISCONNECT, GMAIL_DISCONNECT, GMAIL_CORE_DISCONNECT, GMAIL_FORGET, REVOKE_DEVICE, PAIR,
        ADAPTER_DECLARE, ADAPTER_VERIFY, ADAPTER_APPROVE, ADAPTER_INSTALL,
    }
)  # fmt: skip
ADAPTERS_PATH = "/v1/connectors/adapters"
MAX_PAIRS = 16  # one scope or action to one tool, as many as the Core's contract allows
MAX_FORM_BYTES = 8192  # an address, a token (each percent-encoded) and the ticked scopes
CONNECTORS_PATH, DEVICES_PATH = "/v1/connectors", "/v1/devices"
STATES = {"connected": ("Connected", "ok"), "needs_attention": ("Needs attention", "warn"), "not_connected": ("Not connected", "")}
PROBLEMS = {
    "unauthorised": "The service refused the sign-in. Nothing is read or changed until you relink it.",
    "unreachable": "The service did not answer. Nothing is read or changed until a check succeeds.",
    "unverified": "Not checked since Atlas started. Nothing is read or changed until a check succeeds.",
    "identity_changed": "The account changed: the last sign-in named a different account, so Atlas did not connect it and removed the earlier sign-in. "
    "Connect again to use this app.",
}
ADAPTERS = {
    "atlas_profile": "Atlas's bundled connector. It needs a service or bridge that speaks the Atlas connector profile.",
    "github_issues": "Atlas's built-in GitHub issues reader. The address is one repository, for example https://github.com/owner/repository.",
    "registered": "An adapter registered in this copy of Atlas.",
}
STYLE = (
    ".conn-head{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;justify-content:space-between}.conn-head h3{margin:0}"
    ".state{display:inline-flex;align-items:center;gap:7px;padding:3px 12px;border:1px solid var(--line);border-radius:999px;font-size:.86rem}"
    ".state::before{content:'';width:9px;height:9px;border-radius:50%;background:var(--muted)}"
    ".state.ok::before{background:var(--ok)}.state.warn::before{background:var(--warn)}"
    ".scopes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,170px),1fr));gap:6px 20px}.scopes h4{margin:.6rem 0 .2rem;font-size:.86rem}"
    ".scopes li{margin:.2rem 0;font-size:.92rem}.conn-acts{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.conn-acts form{margin:4px 0}"
)


@dataclass(frozen=True)
class Gmail:
    """What the website knows about the owner's Gmail sign-ins. Read locally: nothing is sent to Google to show it."""

    site: str = "unavailable"  # this website's sign-in: connected, waiting, not_connected or unavailable
    core: str = ""  # the Core's own sign-in for answers; empty when the Core did not say
    last_ok: datetime | None = None
    account: str | None = None  # the address Google named for this sign-in; None when it did not say
    last_check: tuple[datetime | None, bool] = (None, False)  # the last successful check; True when it is history from before a restart
    attachment_text: bool = False
    can_send: bool = False
    checked_for: str | None = None  # the address the last successful check was made for, as stored; None when none was named
    core_last_check: tuple[datetime | None, bool] = (None, False)  # UC-027: the Core's own check; True when nothing is connected now
    core_account: str = ""  # the address the Core's sign-in is for, when the provider named it
    history_unsaved: bool = False  # a last check time could not be written, by the website or the Core


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _words(scope: object) -> str:
    return str(scope).replace("_", " ")


def _when(value: object) -> str:
    """A recorded time in this computer's own time zone; the raw text when it is not a time."""
    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    return f"{moment.astimezone():%d %b %Y, %H:%M %Z}"


def _made_for(address: str | None) -> str:
    return f", made for <strong>{_e(address)}</strong>" if address else ""


def _checked(value: object, before_restart: object = False, checked_for: str | None = None) -> str:
    note = ", before restart; not checked since restart" if value and before_restart is True else ""
    made_for = _made_for(checked_for) if value else ""  # CON-01: the Google address the stored check was made for
    return f"<p>Last successful check: {_e(_when(value)) if value else 'none recorded for this connection yet'}{made_for}{note}.</p>"


def _button(action: str, fields: Mapping[str, str], label: str, quiet: bool = False) -> str:
    hidden = "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())
    return f"<form method='post' action='{action}'>{hidden}<button type='submit'{' class=ghost' if quiet else ''}>{_e(label)}</button></form>"


def _card(ident: str, title: str, state: str, tone: str, body: str) -> str:
    return (
        f"<section class='card' id='{_e(ident)}'><div class='conn-head'><h3>{_e(title)}</h3>"
        f"<p class='state {tone}'><strong>{_e(state)}</strong></p></div>{body}</section>"
    )


def _scopes(reads: list[str], writes: list[str]) -> str:
    def rows(items: list[str]) -> str:
        return "".join(f"<li>{_e(item)}</li>" for item in items) or "<li>Nothing</li>"

    return f"<div class='scopes'><div><h4>Can read</h4><ul>{rows(reads)}</ul></div><div><h4>Can change</h4><ul>{rows(writes)}</ul></div></div>"


def _asks(write: Mapping[str, Any]) -> str:
    return "asks you each time" if write.get("approval") == "always" else "does not ask; it can be undone"


def _link_form(app: Mapping[str, Any], label: str) -> str:
    """The connect form. Scopes are ticked only when the current link already has them."""
    reads, writes = set(app.get("permitted_reads") or []), set(app.get("permitted_writes") or [])
    boxes = "".join(
        f"<label><input type='checkbox' name='read' value='{_e(s)}'{' checked' if s in reads else ''}> Read {_e(_words(s))}</label>"
        for s in app.get("read_scopes") or []
    ) + "".join(
        f"<label><input type='checkbox' name='write' value='{_e(w['name'])}'{' checked' if w['name'] in writes else ''}> {_e(w['title'])} ({_asks(w)})</label>"
        for w in app.get("writes") or []
    )
    return (
        f"<details><summary>{_e(label)} {_e(app['title'])}</summary><p><small>{_e(ADAPTERS.get(str(app.get('adapter')), ''))}</small></p>"
        f"<form method='post' action='{CONNECT}'><input type='hidden' name='connector' value='{_e(app['id'])}'>"
        "<label>Address of the service <input name='address' required maxlength='300' autocomplete='off' spellcheck='false' placeholder='https://'></label>"
        "<label>Access token <input type='password' name='token' required maxlength='500' autocomplete='off'></label>"
        f"<fieldset><legend>Allow only what you tick</legend>{boxes}</fieldset>"
        f"<button type='submit'>{_e(label)} {_e(app['title'])}</button></form>"
        "<p><small>Atlas checks the address once now. The token is kept in the Core's secret store and is not shown again.</small></p></details>"
    )


def _about(app: Mapping[str, Any]) -> str:
    return (
        f"<details><summary>Offline, storage and failures</summary><p>{_e(app.get('offline'))}</p><p>{_e(app.get('retention'))}</p>"
        f"<p>{_e(app.get('failure'))}</p></details>"
    )


def _identity(identity: object) -> str:
    """Which service and which account this link is for: the account only as a fingerprint, never its name."""
    found = identity if isinstance(identity, Mapping) else {}
    service = found.get("service")
    account = found.get("account")
    shown_service = f"Service: {_e(service)}." if service else "Service: not named."
    shown_account = f"Account: fingerprint {_e(account)} (the name is not shown)." if account else "Account: not named by the service."
    return f"<p><small>{shown_service} {shown_account}</small></p>"


def _service_card(app: Mapping[str, Any]) -> str:
    state = str(app.get("state"))
    word, tone = STATES.get(state, (_words(state).capitalize(), "warn"))
    problem = PROBLEMS.get(str(app.get("problem")), "")
    body = f"<p>{_e(app.get('summary'))}</p>" + (f"<p role='alert'>{_e(problem)}</p>" if problem else "")
    if state == "not_connected":
        return _card(str(app["id"]), str(app["title"]), word, tone, body + _link_form(app, "Connect") + _about(app))
    body += _identity(app.get("identity"))
    reads, writes = set(app.get("permitted_reads") or []), set(app.get("permitted_writes") or [])
    listed = _scopes(
        [_words(s).capitalize() + ("" if s in reads else " (you did not allow this)") for s in app.get("read_scopes") or []],
        [f"{w['title']}: {_asks(w)}" if w["name"] in writes else f"{w['title']} (you did not allow this)" for w in app.get("writes") or []],
    )
    this = {"connector": str(app["id"])}
    controls = _button(CHECK, this, "Check now", quiet=True) + _button(DISCONNECT, this, f"Disconnect {app['title']}")
    return _card(
        str(app["id"]),
        str(app["title"]),
        word,
        tone,
        f"{body}{listed}{_checked(app.get('last_ok_at'), app.get('last_ok_before_restart'))}<div class='conn-acts'>{controls}</div>{_link_form(app, 'Relink')}{_about(app)}",
    )


def _gmail_history(last_check: tuple[datetime | None, bool], checked_for: str | None = None) -> str:
    """UC-027: the website sign-in's last successful check while it is not connected. It is history only, never a connection."""
    value, before_restart = last_check
    if value is None:
        return "<p>Last successful check: none recorded for Gmail.</p>"
    if before_restart:
        return f"<p>Last successful check: {_e(_when(value))}{_made_for(checked_for)}, before restart; not connected since restart.</p>"
    return f"<p>Last successful check: {_e(_when(value))}{_made_for(checked_for)}. Not connected now.</p>"


def _core_check(gmail: Gmail) -> str:
    """UC-027: the Core's own account and last successful check, kept apart from the website's."""
    value, not_connected = gmail.core_last_check
    who = f" Core account: {_e(gmail.core_account)}." if gmail.core_account else ""
    if value is None:
        return who + " The Core makes its own checks, and this page does not record them, so no time is shown for it."
    note = "stored; not connected now" if not_connected else "its own check"
    return who + f" Core's last successful check: {_e(_when(value))} ({note})."


def _unsaved(gmail: Gmail) -> str:
    return "<p role='alert'>The last check time could not be stored, so it will not be shown after a restart.</p>" if gmail.history_unsaved else ""


_GMAIL_STATES = {
    "connected": ("Connected", "ok"),
    "waiting": ("Waiting for Google", "warn"),
    "core_connected": ("Core sign-in only", "ok"),
    "core_waiting": ("Core sign-in waiting for Google", "warn"),
    "not_connected": ("Not connected", ""),
}
_SITE_WORDS = {"connected": "connected", "waiting": "waiting for Google", "not_connected": "not connected"}
_CORE_WORDS = {"connected": "connected", "waiting": "waiting for Google", "not_connected": "not connected", "not_configured": "not set up"}


def _gmail_card(gmail: Gmail) -> str:
    """UC-027: two separate sign-ins. The website's (its account, its last successful check, its history) and the Core's (answers only, no
    time shown for it). A Core-only sign-in never takes the website's label, account or check time."""
    site, core = gmail.site, gmail.core
    signed_in = site in ("connected", "waiting") or core in ("connected", "waiting")
    state = site if site in ("connected", "waiting") else f"core_{core}" if core in ("connected", "waiting") else site
    word, tone = _GMAIL_STATES.get(state, ("Not available", ""))
    parts = "<p>Search your mail when you ask, and answer from one message you pick. No copy of your mailbox is made.</p>"
    if signed_in:
        sending = "Send a draft you approved: asks you each time" if gmail.can_send else "Nothing: Atlas cannot send, change or delete mail"
        attachments = "Attachment text (kept encrypted here)" if gmail.attachment_text else "Attachment text (off until its separate safety check has passed)"
        parts += _scopes(["Your mail, read only", attachments], [sending])
        parts += f"<p><small>Website sign-in: {_e(_SITE_WORDS.get(site, 'not available right now'))}.</small></p>"
        if site == "connected":
            who = f"<strong>{_e(gmail.account)}</strong>" if gmail.account else "not named by Google for this sign-in"
            parts += f"<p><small>Account: {who}</small></p>" + _checked(gmail.last_check[0], checked_for=gmail.checked_for)
            relink = "<a href='/mail/connect'>Relink Gmail</a>"
        elif site == "waiting":
            parts += "<p>Waiting for Google to finish the website sign-in. No check is recorded until it does.</p>"
            relink = "<a href='/connections'>Check again</a>"
        else:
            parts += _gmail_history(gmail.last_check, gmail.checked_for) if gmail.last_check[0] is not None else ""
            relink = "<a href='/mail/connect'>Connect Gmail on this website</a>"
        parts += (
            f"<p><small>Core sign-in for answers: {_e(_CORE_WORDS.get(core, 'not reported by the Core'))}. "
            + (_core_check(gmail) if core in ("connected", "waiting") or gmail.core_last_check[0] is not None else "")
            + "</small></p>"
        )
        core_only = _button(GMAIL_CORE_DISCONNECT, {}, "Disconnect the Core's Gmail sign-in only") if core in ("connected", "waiting") else ""
        parts += f"<div class='conn-acts'>{_button(GMAIL_DISCONNECT, {}, 'Disconnect Gmail (website and Core)')}{core_only}{relink}</div>"
    elif site == "not_connected":
        clear = _button(GMAIL_FORGET, {}, "Clear last check history", quiet=True) if gmail.last_check[0] is not None else ""
        parts += (
            _gmail_history(gmail.last_check, gmail.checked_for)
            + f"<p><small>Core sign-in for answers: {_e(_CORE_WORDS.get(core, 'not reported by the Core'))}."
            + (_core_check(gmail) if gmail.core_last_check[0] is not None else "")
            + "</small></p>"
            + "<p>Read only. It needs your own Google client ID, and you sign in on Google's page.</p>"
            + f"<div class='conn-acts'><a class='btn' href='/mail/connect'>Connect Gmail</a>{clear}</div>"
        )
    else:
        parts += "<p>Gmail sign-in is not available right now.</p>"
    return _card("gmail", "Gmail", word, tone, parts + _unsaved(gmail))


def _device_card(device: Mapping[str, Any]) -> str:
    ident = str(device["device_id"])
    name = f"{device.get('label') or 'Unnamed device'} ({ident})"
    paired = f"<p>Paired {_e(_when(device.get('paired_at')))}.</p>"
    if device.get("revoked") or device.get("revoked_at"):
        when = _when(device["revoked_at"]) if device.get("revoked_at") else "at a time that was not recorded"
        return _card(
            ident,
            name,
            "Revoked",
            "",
            f"{paired}<p>Revoked: {_e(when)}. It can no longer use Atlas, and no last successful request is kept for it. "
            "To use it again, pair it as a new device.</p>",
        )
    scopes = _scopes(
        ["Answers from the documents and mail you allowed Atlas to read", "The calendar, contacts, notes and other records it syncs"],
        ["Those records, from its offline queue", "Nothing that needs your approval, and no connections or settings"],
    )
    last = device.get("last_ok_at")
    seen = f"<p>Last successful request: {_e(_when(last)) if last else 'none recorded yet'}.</p>"
    keeps = "<p><small>Atlas keeps only the time of this device's last successful request, until you revoke the device. Revoking clears it.</small></p>"
    return _card(ident, name, "Active", "ok", paired + scopes + seen + keeps + _button(REVOKE_DEVICE, {"device": ident}, f"Revoke {name}"))


def _services(link: Any) -> str:
    if link is None:
        return "<p>The Core is not connected, so apps connected through it cannot be listed.</p>"
    reply = link.fetch(CONNECTORS_PATH)
    listed = reply.get("connectors") if isinstance(reply, dict) else None
    if not isinstance(listed, list):
        return "<p role='alert'>The Core did not return the connected apps, so none are claimed here.</p>"
    linked = [app for app in listed if app.get("state") != "not_connected"]
    offered = [app for app in listed if app.get("state") == "not_connected"]
    offered.sort(key=lambda app: app.get("problem") is None)  # one that needs the owner's attention comes first
    none = "<p>No app is connected.</p>" if not linked else ""
    return (
        f"<h2>Connected apps</h2>{none}<div class='panels'>{''.join(map(_service_card, linked))}</div>"
        f"<h2>Available to connect</h2><div class='panels'>{''.join(map(_service_card, offered))}</div>"
    )


def _devices(link: Any) -> str:
    reply = link.fetch(DEVICES_PATH)
    listed = reply.get("devices") if isinstance(reply, dict) else None
    if not isinstance(listed, list):
        return "<h2>Your devices</h2><p role='alert'>The Core did not return the devices, so none are claimed here.</p>"
    cards = "".join(map(_device_card, listed))
    return (
        "<h2>Your devices</h2>"
        + (f"<div class='panels'>{cards}</div>" if cards else "<p>No device is paired.</p>")
        + "<details><summary>Pair a device</summary><p>This works only for a device that already runs an Atlas client able to reach this Core. "
        "The code works once, for five minutes.</p>" + _button(PAIR, {}, "Show a pairing code") + "</details>"
    )


def _adapter_state(row: Mapping[str, Any]) -> tuple[str, str]:
    if row.get("approved"):
        return "Approved", "ok"
    if row.get("verified"):
        return "Verified, not approved", "warn"
    return "Declared, not verified", ""


def _adapter_form(action: str, fields: Mapping[str, str], label: str, inputs: str = "", quiet: bool = False) -> str:
    hidden = "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())
    return f"<form method='post' action='{action}'>{hidden}{inputs}<button type='submit'{' class=ghost' if quiet else ''}>{_e(label)}</button></form>"


def _adapter_card(row: Mapping[str, Any]) -> str:
    name = str(row.get("name", ""))
    word, tone = _adapter_state(row)
    tools = ", ".join(str(t) for t in row.get("tools") or []) or "nothing"
    body = (
        f"<p>Connects to the catalogue entry <strong>{_e(row.get('connector'))}</strong>. Tools it may use: {_e(tools)}.</p>"
        f"<p><small>Declared form: <code>{_e(str(row.get('digest', ''))[:12])}</code>. The address and token are not kept by Atlas after a check.</small></p>"
    )
    checks = (
        "<label>Address of the server <input name='address' required maxlength='300' autocomplete='off' spellcheck='false' placeholder='https://'></label>"
        "<label>Access token <input type='password' name='token' required maxlength='500' autocomplete='off'></label>"
    )
    controls = _adapter_form(ADAPTER_VERIFY, {"adapter": name}, "Verify", checks, quiet=True)
    if row.get("verified") and not row.get("approved"):
        controls += _adapter_form(ADAPTER_APPROVE, {"adapter": name, "digest": str(row.get("digest", ""))}, "Approve this exact form")
    if row.get("approved"):
        controls += _adapter_form(ADAPTER_INSTALL, {"adapter": name}, "Install this adapter")
    return _card(f"adapter-{name}", name, word, tone, body + f"<div class='conn-acts'>{controls}</div>")


def _adapter_declare_form() -> str:
    return (
        "<details><summary>Declare an adapter</summary><p><small>Declaring only records the form for review. It verifies, approves and installs nothing. "
        "Write each tool pair as <code>name=tool</code>, separated by commas.</small></p>"
        f"<form method='post' action='{ADAPTER_DECLARE}'>"
        "<label>Name <input name='name' required maxlength='40' autocomplete='off' placeholder='tasks-server'></label>"
        "<label>Catalogue entry <input name='connector' required maxlength='30' autocomplete='off' placeholder='work'></label>"
        "<label>Destination hosts <input name='destinations' required maxlength='300' autocomplete='off' placeholder='localhost'></label>"
        "<label>Read scopes to tools <input name='reads' maxlength='600' autocomplete='off' placeholder='tasks=list_tasks'></label>"
        "<label>Write actions to tools <input name='writes' maxlength='600' autocomplete='off' placeholder='post_message=send_message'></label>"
        "<button type='submit'>Declare adapter</button></form></details>"
    )


def _adapters(link: Any) -> str:
    """CON-01: the owner's MCP adapter registrations, each with its own verify, approve and install steps. Shown only as the Core reports them."""
    reply = link.fetch(ADAPTERS_PATH)
    listed = reply.get("adapters") if isinstance(reply, dict) else None
    if not isinstance(listed, list):
        return "<h2>Adapters you declared</h2><p role='alert'>The Core did not return the adapters, so none are claimed here.</p>"
    cards = "".join(_adapter_card(row) for row in listed if isinstance(row, dict))
    empty = "" if cards else "<p>No adapter is declared.</p>"
    return f"<h2>Adapters you declared</h2>{empty}<div class='panels'>{cards}</div>{_adapter_declare_form()}"


def _receipt(text: str, extra: str = "") -> str:
    return f"<section class='card' role='status'><h2>Receipt</h2><p>{_e(text)}</p>{extra}</section>"


def page(link: Any, gmail: Gmail, receipt: str = "") -> bytes:
    """Render the Connections page listing each connected service and what it may read or change."""
    body = (
        "<div class='content-head'><h1>Connections</h1>"
        "<p class='lead'>What Atlas is connected to, and what each connection may read or change. Nothing connects by itself.</p></div>"
        f"{receipt}<p class='pill-row'><a href='/consent'>Your files and records</a><a href='/sites'>Signed-in sites</a><a href='/settings'>Settings</a></p>"
        f"<h2>Mail</h2><div class='panels'>{_gmail_card(gmail)}</div>{_services(link)}"
        f"{_adapters(link) if link is not None else ''}{_devices(link) if link is not None else ''}"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas connections</title><style>{_CSS}{STYLE}</style></head><body>{open_shell('settings')}{body}{close_shell()}</body></html>"
    ).encode()


def _first(form: Mapping[str, list[str]], name: str) -> str:
    return (form.get(name) or [""])[0]


def _allowed(reply: Mapping[str, Any]) -> str:
    titles = {w["name"]: w["title"] for w in reply.get("writes") or []}
    reads = ", ".join(_words(s) for s in reply.get("permitted_reads") or []) or "nothing"
    writes = ", ".join(str(titles.get(w, w)) for w in reply.get("permitted_writes") or []) or "nothing"
    return f"Allowed to read: {reads}. Allowed to change: {writes}."


def _connect(form: Mapping[str, list[str]], link: Any) -> str:
    reads, writes = form.get("read") or [], form.get("write") or []
    if not reads and not writes:
        return "Not connected: tick at least one thing this connection may read or change. Nothing was sent."
    reply = link.connect_connector(_first(form, "connector"), _first(form, "address").strip(), _first(form, "token").strip(), reads, writes)
    if reply is None:
        return "The Core did not accept that connection. Check the address and token, then look at the state below."
    if reply.get("state") == "connected":
        return f"{reply['title']}: connected. The service answered at {_when(reply.get('last_ok_at'))}. {_allowed(reply)}"
    problem = PROBLEMS.get(str(reply.get("problem")), "")
    if reply.get("state") == "needs_attention":
        return f"{reply['title']}: saved, not working yet. {problem}"
    return f"{reply['title']}: not connected, and any earlier sign-in for it was removed. {problem}"


def _check(form: Mapping[str, list[str]], link: Any) -> str:
    reply = link.check_connector(_first(form, "connector"))
    if reply is None:
        return "The Core did not run that check. Look at the state below."
    if reply.get("state") == "connected":
        return f"{reply['title']}: the service answered at {_when(reply.get('last_ok_at'))}."
    return f"{reply['title']}: the check failed. {PROBLEMS.get(str(reply.get('problem')), '')}"


def _disconnect(form: Mapping[str, list[str]], link: Any) -> str:
    reply = link.disconnect_connector(_first(form, "connector"))
    if reply is None or reply.get("state") != "not_connected":
        return "The Core did not confirm the disconnection. Check the state below."
    return f"{reply.get('title')}: disconnected. The Core deleted its stored sign-in and now reports Not connected."


def _revoke(form: Mapping[str, list[str]], link: Any) -> str:
    device = _first(form, "device")
    reply = link.revoke_device(device)
    if reply is None or reply.get("revoked") is not True:
        return "The Core did not revoke that device. The last owner cannot be revoked. Check the state below."
    return f"Device {device}: revoked. It can no longer use Atlas, and its last successful request is cleared. The revocation time is on its card below."


def _pair(link: Any) -> str:
    offer = link.pairing_offer()
    if offer is None:
        return _receipt("The Core did not open a pairing code.")
    extra = (
        f"<p>Code: <code>{_e(offer['code'])}</code></p><p>Works once, until {_e(_when(offer['expires_at']))}. No device is paired until one uses it.</p>"
        f"<p><small>The device must show this Core fingerprint: <code>{_e(offer['core_fingerprint'])}</code></small></p>"
    )
    return _receipt("Pairing code opened.", extra)


def _pairs_text(text: str, key: str) -> list[dict[str, str]]:
    """`scope=tool` pairs written by the owner. A malformed pair stops the declaration here; nothing is sent to the Core."""
    pairs = []
    for item in (part.strip() for part in text.split(",")):
        if not item:
            continue
        left, sep, right = item.partition("=")
        if not sep or not left.strip() or not right.strip():
            raise ValueError(item)
        pairs.append({key: left.strip(), "tool": right.strip()})
    if len(pairs) > MAX_PAIRS:
        raise ValueError("too many")
    return pairs


def _adapter_declare(form: Mapping[str, list[str]], link: Any) -> str:
    hosts = [host.strip() for host in _first(form, "destinations").split(",") if host.strip()]
    try:
        body = {
            "name": _first(form, "name").strip(),
            "connector": _first(form, "connector").strip(),
            "destinations": hosts,
            "read_tools": _pairs_text(_first(form, "reads"), "scope"),
            "write_tools": _pairs_text(_first(form, "writes"), "action"),
        }
    except ValueError:
        return "Not declared: write each pair as name=tool, separated by commas. Nothing was sent."
    reply = link.declare_adapter(body)
    if reply is None:
        return "The Core did not declare that adapter. Check the name, catalogue entry, destinations and tools, then look at the state below."
    return f"{reply.get('name')}: declared. It is not verified, approved or installed yet."


def _adapter_verify(form: Mapping[str, list[str]], link: Any) -> str:
    name = _first(form, "adapter").strip()
    reply = link.verify_adapter(name, _first(form, "address").strip(), _first(form, "token").strip())
    if reply is None:
        return "The Core did not run that check. Look at the state below."
    verdict = reply.get("verdict")
    if verdict == "ok":
        return f"{name}: verified. Approve the form to allow installation."
    if verdict == "tool_missing":
        missing = ", ".join(str(t) for t in reply.get("missing_tools") or []) or "a mapped tool"
        return f"{name}: not verified. The server does not offer {missing}. Nothing is approved."
    if verdict == "unauthorised":
        return f"{name}: not verified. The server refused the token. Nothing is approved."
    return f"{name}: not verified. The server did not answer, or the address is not one of its declared destinations. Nothing is approved."


def _adapter_approve(form: Mapping[str, list[str]], link: Any) -> str:
    name = _first(form, "adapter").strip()
    reply = link.approve_adapter(name, _first(form, "digest").strip())
    if reply is None or reply.get("approved") is not True:
        return f"{name}: not approved. It must be verified first, and the declared form must be the one that was checked."
    return f"{name}: approved. Install it to use it."


def _adapter_install(form: Mapping[str, list[str]], link: Any) -> str:
    name = _first(form, "adapter").strip()
    reply = link.install_adapter(name)
    if reply is None or reply.get("approved") is not True:
        return f"{name}: not installed. It must be approved and verified. Nothing changed."
    return f"{name}: installed. The earlier connection for {reply.get('connector')} was removed; connect {reply.get('connector')} again to use it."


def handle(path: str, form: Mapping[str, list[str]], link: Any) -> str:
    """One owner step sent to the Core. Returns its receipt; the page is then read again, so it shows the Core's state and not the request."""
    if link is None:
        return _receipt("The Core is not connected. Nothing was changed.")
    if path == PAIR:
        return _pair(link)
    if path in (ADAPTER_DECLARE, ADAPTER_VERIFY, ADAPTER_APPROVE, ADAPTER_INSTALL):
        adapter_step = {
            ADAPTER_DECLARE: _adapter_declare,
            ADAPTER_VERIFY: _adapter_verify,
            ADAPTER_APPROVE: _adapter_approve,
            ADAPTER_INSTALL: _adapter_install,
        }
        return _receipt(adapter_step[path](form, link))
    step = {CONNECT: _connect, CHECK: _check, DISCONNECT: _disconnect, REVOKE_DEVICE: _revoke}[path]
    return _receipt(step(form, link))


def gmail_receipt(text: str) -> str:
    """Build the receipt text shown for a Gmail message."""
    return _receipt(text)
