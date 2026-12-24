"""The Finance screen of the local website (SCR-01): the Core's owner finance summary, shown as plain text, with the owner's
entry, correction, removal and statement reconciliation forms (FIN-02..04, UC-L23), the unusual-spending notice the Core's watcher
raises (FIN-02) and the portfolio snapshot panel with its preview before saving (FIN-05).

The website never opens the finance store. It asks the Core, through `fetch` and `post` (signed, enrolled owner client), for
`/v1/finance/summary` and the finance routes. Every figure and every decision is made by the Core; this page validates the
shape of a form so a bad value is refused before a call, shows the Core's answer escaped, and never claims a save it did not get.
Without a Core connection the page says so and offers no form.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from collections.abc import Callable, Iterable
from datetime import date, datetime
from decimal import Decimal
from html import escape
from typing import Any

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

Fetch = Callable[[str], dict[str, Any] | None]
Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]

NOT_CONNECTED = empty_state(
    "Finance is not connected",
    "Finance records are shown only through the running Core, which checks your permission. An exported copy cannot see a withdrawn permission, so it is not shown. Check Privacy and sources, or close Atlas and start it again.",
    "/home",
    "Back to home",
)
SIGN_IN = "Sign in to the Core to use this page. Nothing is saved until the Core is connected."
SUMMARY_PATH = "/v1/finance/summary"
ENTRY_PATH = "/v1/finance/entry"  # the Core's owner entry route (add)
REMOVE_PATH = "/v1/finance/entry/remove"
RECONCILE_PATH = "/v1/finance/statement-reconcile"
BANK_STATEMENT_PATH = "/v1/finance/bank-statement"  # FIN-03: the Core's owner CSV or OFX import
STATEMENT_PATH = "/finance/bank-statement"
# website path -> the Core route it calls; the website paths are the only ones this module accepts
MONTH_PATH = "/finance/month-evidence"  # UC-017: the records behind one displayed month and currency
CORE_MONTH_PATH = "/v1/finance/month-evidence"
POST_PATHS = frozenset({"/finance/entry", "/finance/edit", "/finance/remove", "/finance/reconcile", STATEMENT_PATH})
# UC-L23: the owner's duplicate confirmation and its undo, both sent to the Core's entry route
DUPLICATE_PATHS = frozenset({"/finance/duplicate", "/finance/duplicate/clear"})
# FIN-05: preview a holdings snapshot, then save exactly the reviewed one
PORTFOLIO_PATHS = frozenset({"/finance/portfolio/preview", "/finance/portfolio/save"})
PORTFOLIO_PREVIEW_PATH = "/v1/finance/portfolio/preview"
MONTH_PATHS = frozenset({MONTH_PATH})  # a read, kept apart from the writing forms
PORTFOLIO_SAVED_PATH = "/v1/finance/portfolio/saved"
NOTIFICATIONS_PATH = "/v1/notifications"
# PRD-O02: website Ask path -> the one restricted domain it names; the Core's route re-checks that domain's grant
ASK_PATHS = {"/finance/ask": "finance", "/health/ask": "health"}
CORE_ASK_PATH = "/v1/domain/ask"
MAX_ASK_QUESTION = 500  # RestrictedDomainQuestion in the 1.1 contract
MAX_ASK_LINES = 200
MAX_ASK_LINE = 400
MAX_PICKED = 8  # RestrictedDomainQuestion.record_ids: every picked record is given to the model
MAX_ASK_FORM = 3 * 80_000  # a URL-encoded character is at most three bytes; the Core limits the request itself
_DOMAIN_LABELS = {"finance": "Finance", "health": "Health"}
MAX_SNAPSHOT_BYTES = 64 * 1024  # the Core's request body limit
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_REVISION = re.compile(r"^(?:0|[1-9][0-9]{0,8})$")
_EXAMPLE_SNAPSHOT = (
    '{"version": 1, "priced_on": "2026-01-31", "positions": [{"position_id": "lot-1", "account_id": "broker", '
    '"pie_id": "main", "instrument_id": "FUND-A", "currency": "EUR", "value_minor": 12500}]}'
)
MAX_LISTS_BYTES = 256 * 1024
MAX_STATEMENT_BYTES = 36 * 1024  # the Core's OwnerBankStatementImport caps content_base64 at 48 KiB, so the raw file is at most 36 KiB
STATEMENT_FORMATS = ("csv", "ofx")
DATE_ORDERS = ("iso", "dmy", "mdy")
_ACCOUNT = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_SKIP_REASONS = {
    "bad_date": "the date was not recognised",
    "bad_amount": "the amount was not recognised",
    "future_date": "the date is in the future",
    "bad_row": "the row was not understood",
}
KINDS = ("expense", "income", "planned_bill")
_ID = re.compile(r"^manual-fin-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_AMOUNT = re.compile(r"^(?:0|[1-9][0-9]{0,11})\.[0-9]{2,6}$")
_WHOLE = re.compile(r"^[1-9][0-9]{0,11}$")
_ONE_PLACE = re.compile(r"^[0-9]{1,12}\.[0-9]$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_RECORD_ID = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_MONTH = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
_CURSOR = re.compile(r"^(0|[1-9][0-9]{0,8}):[a-f0-9]{64}$")
_TEXT_CONTROL = re.compile(r"[\x00-\x1f]")
_STATES = {"ready": "Ready", "empty": "No entries yet", "denied": "Not allowed by your finance grant"}
_SECTIONS = (
    ("planned_bills", "Planned bills"),
    ("recurring_charges", "Recurring charges"),
    ("cash_flow", "Cash flow"),
    ("months", "Months"),
)
_NOT_SAVED = "Not saved: the Core refused it, so nothing was saved."


def _text(value: object) -> str:
    return escape(str(value), quote=True)


_CELL_NAMES = {"record_ids": "source records", "record_id": "source record", "plan_id": "source record", "matching_expense_id": "matching expense record"}


def _cell(name: str, value: object) -> str:
    shown = ", ".join(str(item) for item in value) if isinstance(value, list) else value
    return f"<td>{_text(_CELL_NAMES.get(name, name))}: {_text(shown)}</td>"


def _month_button(month: object, currency: object, cursor: str = "", label: str = "Show contributing records") -> str:
    hidden = {"month": month, "currency": currency, **({"cursor": cursor} if cursor else {})}
    fields = "".join(f"<input type='hidden' name='{name}' value='{_text(value)}'>" for name, value in hidden.items())
    return f"<form method='post' action='{MONTH_PATH}'>{fields}<button type='submit'>{_text(label)}</button></form>"


def _rows(items: list[Any], currency: object = None) -> str:
    """One row per item. With `currency`, a row that names a month also opens that month's records in its own (or the given) currency."""
    out = []
    for item in items:
        cells = "".join(_cell(k, v) for k, v in item.items()) if isinstance(item, dict) else f"<td>{_text(item)}</td>"
        if currency is not None and isinstance(item, dict) and "month" in item:
            cells += f"<td>{_month_button(item['month'], item.get('currency', currency))}</td>"
        out.append(f"<tr>{cells}</tr>")
    return "".join(out)


def _month_evidence(evidence: dict[str, Any] | None) -> str:
    """UC-017 and PRD-O02: the Core's records for one month and currency, each with its id, and the owner's pick of records to ask about."""
    if evidence is None:
        return ""
    if evidence.get("state") != "ready":
        reason = {"changed": "The records changed. Open the month again.", "denied": "Your Finance grant does not allow this."}
        return _notice(reason.get(str(evidence.get("state")), "The records for that month cannot be shown."))
    month, currency = evidence.get("month"), evidence.get("currency")
    rows = "".join(
        f"<tr><td><input type='checkbox' name='pick_{index}' value='{_text(r.get('record_id'))}' aria-label='Ask about record {_text(r.get('record_id'))}'></td>"
        + "".join(f"<td>{_text(r.get(key, ''))}</td>" for key in ("record_id", "date", "amount", "kind", "payee", "category"))
        + "</tr>"
        for index, r in enumerate(evidence.get("rows", []))
    )
    heads = "".join(f"<th>{h}</th>" for h in ("Pick", "Record id", "Date", "Amount", "Kind", "Payee", "Category"))
    pages = "".join(
        _month_button(month, currency, evidence[key], label) for key, label in (("previous", "Previous records"), ("next", "Next records")) if evidence.get(key)
    )
    return (
        f"<section><h2>Records for {_text(month)}, {_text(currency)}</h2>"
        f"<p>{_text(evidence.get('count'))} records. Income {_text(evidence.get('income'))}, expense {_text(evidence.get('expense'))}, "
        f"net {_text(evidence.get('net'))}. Computed by code from these records.</p>"
        f"<form method='post' action='/finance/ask'><table><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table>"
        f"<label>Finance question about the picked records (1 to {MAX_PICKED}) <input name='question' required maxlength='{MAX_ASK_QUESTION}'></label>"
        f"<button type='submit'>Ask about picked Finance records</button></form>{pages}</section>"
    )


def stored_picker(domain: str, choices: list[tuple[str, str]]) -> str:
    """PRD-O02: the owner picks stored records of one domain; only those are read for the answer."""
    if not choices:
        return ""
    label = _DOMAIN_LABELS[domain]
    boxes = "".join(
        f"<label><input type='checkbox' name='pick_{index}' value='{_text(identity)}'> {_text(text)} (record {_text(identity)})</label>"
        for index, (identity, text) in enumerate(choices)
    )
    return (
        f"<section><h2>Ask about stored {label} records</h2><p>Only the records you pick are read, under your {label} grant. Nothing is saved.</p>"
        f"<form method='post' action='/{domain}/ask'>{boxes}"
        f"<label>{label} question about the picked records (1 to {MAX_PICKED}) <input name='question' required maxlength='{MAX_ASK_QUESTION}'></label>"
        f"<button type='submit'>Ask about picked {label} records</button></form></section>"
    )


def _notice(text: str) -> str:
    return f"<p class='notice' role='status'>{_text(text)}</p>" if text else ""


def _fresh_id() -> str:
    return f"manual-fin-{uuid.uuid4()}"


def _duplicates(groups: object) -> str:
    if not isinstance(groups, list) or not groups:
        return ""
    items = "".join(f"<li>{_text(', '.join(str(i) for i in group))}</li>" for group in groups if isinstance(group, list))
    return (
        "<h2>Possible duplicates</h2>"
        "<p>These records look like one transaction recorded twice. Every one is still counted; nothing was removed or merged.</p>"
        f"<ul>{items}</ul>"
    )


def _record_line(row: dict[str, Any]) -> str:
    return (
        f"{_text(row.get('date'))}, {_text(row.get('amount'))} {_text(row.get('currency'))}, {_text(row.get('description'))} "
        f"(record {_text(row.get('record_id'))})"
    )


def _confirmed(records: list[dict[str, Any]]) -> str:
    """Each confirmed repeat beside the original it repeats. Both stay stored; the repeat is not counted."""
    known = {row.get("record_id"): row for row in records}
    items = []
    for row in records:
        if "duplicate_of" not in row:
            continue
        original = known.get(row["duplicate_of"])
        of = _record_line(original) if original else f"record {_text(row['duplicate_of'])}"
        items.append(
            f"<li>{_record_line(row)} is a confirmed repeat of {of}. Both are kept; it is counted once."
            f"<form method='post' action='/finance/duplicate/clear'><input type='hidden' name='id' value='{_text(row.get('record_id'))}'>"
            "<button type='submit'>Not a duplicate: count both</button></form></li>"
        )
    return f"<h2>Confirmed duplicates</h2><ul>{''.join(items)}</ul>" if items else ""


def _confirm_forms(groups: object, records: list[dict[str, Any]]) -> str:
    """One form per group of look-alikes: the owner picks the repeat and the original it repeats. Nothing is preselected."""
    known = {row.get("record_id"): row for row in records}
    forms = []
    for group in groups if isinstance(groups, list) else []:
        rows = [known[i] for i in group if i in known]
        if not rows[1:]:  # one record cannot repeat itself
            continue
        options = "<option value=''>choose</option>" + "".join(f"<option value='{_text(r['record_id'])}'>{_record_line(r)}</option>" for r in rows)
        forms.append(
            "<form method='post' action='/finance/duplicate'>"
            f"<label>This record is a repeat <select name='id' required>{options}</select></label>"
            f"<label>of this original <select name='original' required>{options}</select></label>"
            "<button type='submit'>Confirm duplicate</button></form>"
        )
    if not forms:
        return ""
    return "<p>Confirm only if both are the same purchase. Equal purchases that really happened twice stay counted.</p>" + "".join(forms)


def _entry_fields(identity: str, values: dict[str, str]) -> str:
    def value(name: str, default: str = "") -> str:
        return _text(values.get(name, default))

    kinds = "".join(f"<option value='{k}'{' selected' if values.get('kind', 'expense') == k else ''}>{k}</option>" for k in KINDS)
    return (
        f"<input type='hidden' name='id' value='{_text(identity)}'>"
        f"<label>Date <input name='date' type='date' required value='{value('date')}'></label>"
        f"<label>Amount <input name='amount' inputmode='decimal' required value='{value('amount')}'></label>"
        f"<label>Currency <input name='currency' required maxlength='3' value='{value('currency', 'EUR')}'></label>"
        f"<label>Kind <select name='kind'>{kinds}</select></label>"
        f"<label>Category <input name='category' required maxlength='60' value='{value('category')}'></label>"
        f"<label>Description <input name='description' required maxlength='120' value='{value('description')}'></label>"
    )


def _forms() -> str:
    return (
        "<h2>Record an entry</h2>"
        "<form method='post' action='/finance/entry'>" + _entry_fields(_fresh_id(), {}) + "<button type='submit'>Save entry</button></form>"
        "<h2>Correct an entry</h2><p>The corrected entry is saved first, then the old one is removed. If the old one cannot be removed, it stays counted and the page says so.</p>"
        "<form method='post' action='/finance/edit'>"
        "<label>Record id to replace <input name='replaces' required pattern='manual-fin-.*' placeholder='manual-fin-...'></label>"
        + _entry_fields(_fresh_id(), {})
        + "<button type='submit'>Save correction</button></form>"
        "<h2>Remove an entry</h2>"
        "<form method='post' action='/finance/remove'>"
        "<label>Record id <input name='id' required pattern='manual-fin-.*' placeholder='manual-fin-...'></label>"
        "<button type='submit'>Remove entry</button></form>"
        "<h2>Reconcile a statement</h2>"
        "<p>Paste one JSON object with two lists, &quot;statement&quot; and &quot;ledger&quot;. Each row has id, booked_on, currency, amount_minor and reference.</p>"
        "<form method='post' action='/finance/reconcile'>"
        "<label>Lists <textarea name='lists' rows='8' required></textarea></label>"
        "<button type='submit'>Reconcile</button></form>" + _statement_form()
    )


def _statement_form() -> str:
    formats = "".join(f"<option value='{f}'>{f.upper()}</option>" for f in STATEMENT_FORMATS)
    orders = "".join(f"<option value='{o}'>{o}</option>" for o in DATE_ORDERS)
    return (
        "<h2>Import a bank statement</h2>"
        f"<p>Choose a CSV or OFX export from your bank, or paste its text. Files up to {MAX_STATEMENT_BYTES // 1024} KiB. "
        "Rows already saved are not added again. Skipped rows are listed by line number and reason.</p>"
        f"<form method='post' action='{STATEMENT_PATH}' enctype='multipart/form-data'>"
        f"<label>Format <select name='format'>{formats}</select></label>"
        "<label>Statement file <input type='file' name='file' accept='.csv,.ofx,.qfx,text/csv'></label>"
        "<label>Or paste the statement text <textarea name='paste' rows='6'></textarea></label>"
        "<label>Account label <input name='account' required maxlength='80' pattern='[A-Za-z0-9._-]+'></label>"
        "<label>Currency <input name='currency' required maxlength='3' pattern='[A-Z]{3}' value='EUR'></label>"
        f"<label>Dates are <select name='date_order'>{orders}</select></label>"
        "<button type='submit'>Import statement</button></form>"
    )


def _statement_receipt(receipt: dict[str, Any] | None) -> str:
    if receipt is None:
        return ""
    skipped = receipt.get("skipped", [])
    lines = "".join(
        f"<li>line {_text(item.get('line'))}: {_text(_SKIP_REASONS.get(str(item.get('code')), _SKIP_REASONS['bad_row']))}</li>"
        for item in skipped
        if isinstance(item, dict)
    )
    return (
        "<h2>Statement import</h2><ul>"
        f"<li>Added: {_text(receipt['added'])}</li>"
        f"<li>Already saved: {_text(receipt['already_saved'])}</li>"
        f"<li>Skipped: {_text(len(skipped))}</li></ul>" + (f"<ul>{lines}</ul>" if lines else "")
    )


def _bucket(title: str, items: list[str]) -> str:
    shown = ", ".join(_text(item) for item in items)
    return f"<li>{_text(title)}: {len(items)}{(' (' + shown + ')') if items else ''}</li>"


def _statement_checks(statements: object) -> str:
    """UC-017: each saved statement's opening balance, the recorded income and expenses and the closing balance, as the Core computed them."""
    rows = [s for s in statements if isinstance(s, dict)] if isinstance(statements, list) else []
    if not rows:
        return ""
    items = []
    for s in rows:
        head = f"{_text(s.get('period_start'))} to {_text(s.get('period_end'))}, {_text(s.get('currency'))}"
        if s.get("computed_closing") is None:
            sums = f"Opening {_text(s.get('opening'))}, stated closing {_text(s.get('closing'))}. Not reconciled: the recorded entries do not cover it."
        else:
            used = ", ".join(_text(i) for i in s.get("transaction_ids") or []) or "none"
            sums = (
                f"Opening {_text(s.get('opening'))} + income {_text(s.get('income'))} - expenses {_text(s.get('expenses'))} "
                f"= {_text(s.get('computed_closing'))}. Stated closing {_text(s.get('closing'))}, difference {_text(s.get('difference'))}. "
                f"Records used: {used}."
            )
        source = f" Statement record: {_text(s['statement_id'])}." if s.get("statement_id") else ""
        items.append(f"<li>{head}: {sums}{source}</li>")
    return f"<h2>Statement balances</h2><p>One currency at a time; nothing is converted.</p><ul>{''.join(items)}</ul>"


def ask_form(domain: str) -> str:
    """PRD-O02: a separately labelled question for one domain. Only the lines pasted here are given to the local model."""
    label = _DOMAIN_LABELS[domain]
    return (
        f"<section><h2>Ask about {label} lines</h2>"
        f"<p>The local model reads only the lines you put here, under your {label} grant. Nothing is saved.</p>"
        f"<form method='post' action='/{domain}/ask'>"
        f"<label>{label} question <input name='question' required maxlength='{MAX_ASK_QUESTION}'></label>"
        f"<label>{label} lines, one record per line <textarea name='lines' rows='6' required></textarea></label>"
        f"<button type='submit'>Ask about {label}</button></form></section>"
    )


def ask_result(domain: str, form: dict[str, str], post: Post) -> str:
    """One signed Core Ask; the answer, its checked quotes and its limits as the Core returned them. A long or empty input is refused, never cut."""
    label = _DOMAIN_LABELS[domain]
    question = form.get("question", "").strip()
    lines = [line.strip() for line in form.get("lines", "").splitlines() if line.strip()]
    picked = list(dict.fromkeys(value for key, value in form.items() if key.startswith("pick_")))
    asked = 1 <= len(question) <= MAX_ASK_QUESTION and question.isprintable()
    body: dict[str, Any] = {"domain": domain, "question": question}
    if picked or "lines" not in form:
        if not asked or not 1 <= len(picked) <= MAX_PICKED or not all(_RECORD_ID.match(i) for i in picked):
            return _notice(f"Give one question and pick 1 to {MAX_PICKED} stored records. Nothing was asked.")
        body["record_ids"] = picked
    else:
        if not asked or not 1 <= len(lines) <= MAX_ASK_LINES or any(len(line) > MAX_ASK_LINE for line in lines):
            return _notice(f"Give one question and 1 to {MAX_ASK_LINES} lines of at most {MAX_ASK_LINE} characters. Nothing was asked.")
        body["lines"] = lines
    reply = post(CORE_ASK_PATH, body)
    if not isinstance(reply, dict) or not isinstance(reply.get("answer"), str) or not isinstance(reply.get("citations"), list):
        return _notice(f"The Core did not answer: the {label} grant may be off or no local model is available.")
    quotes = "".join(
        f"<li>{_cited_record(label, picked, c)}{label} source, exact quote: <span class='quote'>{_text(c.get('quote'))}</span></li>"
        for c in reply["citations"]
        if isinstance(c, dict)
    )
    checked = (reply.get("verification") or {}).get("status", "unverified")
    limits = ", ".join(_text(str(item).replace("_", " ")) for item in reply.get("limitations") or [])
    return (
        f"<h2>{label} answer</h2><p>Question: {_text(question)}</p><p>{_text(reply['answer'])}</p>"
        f"<p>Check: {_text(str(checked).replace('_', ' '))}.</p>"
        + (f"<ul class='citations'>{quotes}</ul>" if quotes else f"<p>No {label} quote supports an answer.</p>")
        + (f"<p>Limits: {limits}.</p>" if limits else "")
    )


def _cited_record(label: str, picked: list[str], citation: dict[str, Any]) -> str:
    """The stored row a citation points at: the Core numbers picked records in the order sent."""
    block = ((citation.get("evidence") or {}).get("locator") or {}).get("block")
    if not picked or type(block) is not int or not 0 <= block < len(picked):
        return ""
    return f"Stored {label} record {_text(picked[block])}, line {block + 1}. "


def _reconciliation(answer: dict[str, Any] | None) -> str:
    if answer is None:
        return ""
    matched = answer.get("matched", [])
    ambiguous = answer.get("ambiguous", [])
    return (
        "<h2>Reconciliation</h2><ul>"
        + _bucket("Matched", [f"{m.get('statement_id')} = {m.get('ledger_id')}" for m in matched if isinstance(m, dict)])
        + _bucket("Only in the statement", [str(i) for i in answer.get("only_statement", [])])
        + _bucket("Only in the ledger", [str(i) for i in answer.get("only_ledger", [])])
        + _bucket("Ambiguous (not matched)", [f"{a.get('statement_ids')} / {a.get('ledger_ids')}" for a in ambiguous if isinstance(a, dict)])
        + "</ul>"
    )


def watch_notice(fetch: Fetch | None) -> str:
    """FIN-02: one notice for each unusual transaction the Core's watcher has kept and the owner has not dismissed. The Core's notification
    is content-free, so the notice names no amount or payee; the Core lists none without a current Finance grant."""
    reply = fetch(NOTIFICATIONS_PATH) if fetch is not None else None
    items = reply.get("notifications") if isinstance(reply, dict) else None
    return "".join(
        "<p class='notice' role='status'>Unusual spending: a recent expense is much larger than usual for its category "
        f"(noticed {_text(item.get('at', ''))}). <a href='/finance'>Review your Finance records</a>.</p>"
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and item.get("kind") == "unusual_transaction"
    )


def _percent(bps: object) -> str:
    return f"{bps // 100}.{bps % 100:02d}%" if isinstance(bps, int) else "not available"


def _table(heads: tuple[str, ...], rows: Iterable[tuple[object, ...]]) -> str:
    head = "".join(f"<th>{_text(h)}</th>" for h in heads)
    body = "".join("<tr>" + "".join(f"<td>{_text(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _allocation(preview: dict[str, Any]) -> str:
    """The Core's figures as they are: one table per account and currency. Nothing is added up or converted here."""
    parts = [f"<p>Valued on {_text(preview.get('priced_on'))}. Amounts are whole minor units (cents) of each currency.</p>"]
    for account in preview.get("accounts", []):
        rows = [(h["instrument_id"], h["value_minor"], _percent(h["share_bps"])) for h in account["holdings"]]
        parts.append(
            f"<h3>Account {_text(account['account_id'])}, {_text(account['currency'])}: total {_text(account['total_minor'])}</h3>"
            + _table(("Instrument", "Value", "Share of this account and currency"), rows)
        )
    if not preview.get("accounts"):
        parts.append("<p>This snapshot has no holdings.</p>")
    exposures = [
        (e["instrument_id"], e["currency"], e["value_minor"], "; ".join(" / ".join(source) for source in e["sources"])) for e in preview.get("exposures", [])
    ]
    if exposures:
        parts.append(
            "<h3>Exposure by instrument and currency</h3>"
            + _table(("Instrument", "Currency", "Value", "Source positions (account / pie / position)"), exposures)
        )
    totals = [(currency, total) for currency, total in preview.get("totals_by_currency", {}).items()]
    if totals:
        parts.append("<h3>Totals by currency</h3>" + _table(("Currency", "Total"), totals))
    return "".join(parts)


def _saved_snapshot(fetch: Fetch | None) -> dict[str, Any] | None:
    reply = fetch(PORTFOLIO_SAVED_PATH) if fetch is not None else None
    if not isinstance(reply, dict) or not isinstance(reply.get("revision"), int) or "preview" not in reply:
        return None
    return reply


def portfolio_panel(fetch: Fetch | None, *, can_write: bool = False, review: dict[str, str] | None = None) -> str:
    """FIN-05: the saved snapshot, the preview under review (if any) and the input form. `review` holds the preview's HTML, the exact
    document, its digest and the revision it would replace."""
    saved = _saved_snapshot(fetch)
    parts = ["<h2>Portfolio snapshot</h2>"]
    if review is not None:
        parts.append(
            "<h3>Preview: not saved yet</h3>"
            + review["allocation"]
            + "<form method='post' action='/finance/portfolio/save'>"
            + "".join(f"<input type='hidden' name='{name}' value='{_text(review[name])}'>" for name in ("document", "digest", "revision"))
            + "<button type='submit'>Save this snapshot</button></form>"
        )
    if saved is None:
        parts.append("<p>The saved snapshot is not available. Saving needs your Finance grant.</p>")
    elif saved["preview"] is None:
        parts.append("<p>No snapshot is saved.</p>")
    else:
        parts.append("<h3>Saved snapshot</h3>" + _allocation(saved["preview"]))
    if can_write:
        parts.append(
            "<form method='post' action='/finance/portfolio/preview'>"
            "<p>Paste one JSON snapshot: version, priced_on and positions (position_id, account_id, pie_id, instrument_id, currency, "
            f"value_minor). Example: <code>{_text(_EXAMPLE_SNAPSHOT)}</code></p>"
            "<label>Holdings snapshot <textarea name='snapshot' rows='8' required></textarea></label>"
            "<button type='submit'>Preview snapshot</button></form>"
        )
    return "".join(parts)


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError  # the Core refuses a repeated field; it must not be dropped silently here
    return dict(pairs)


def _document(raw: str) -> dict[str, Any] | None:
    try:
        value = json.loads(raw, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) and len(json.dumps(value).encode()) <= MAX_SNAPSHOT_BYTES else None


def _preview_portfolio(post: Post, fetch: Fetch, raw: str) -> tuple[str, dict[str, str] | None]:
    document = _document(raw)
    answer = post(PORTFOLIO_PREVIEW_PATH, document) if document is not None else None
    if not isinstance(answer, dict) or not isinstance(answer.get("accounts"), list) or not _SHA256.match(str(answer.get("snapshot_sha256"))):
        return "That snapshot is not valid, so nothing was saved. Check the fields, amounts and date, then preview again.", None
    saved = _saved_snapshot(fetch)
    if saved is None:
        return "Previewed only: the saved snapshot cannot be read, so it cannot be saved. Check your Finance grant.", None
    review = {
        "allocation": _allocation(answer),
        "document": json.dumps(document),
        "digest": answer["snapshot_sha256"],
        "revision": str(saved["revision"]),
    }
    return "Preview ready. Nothing is saved until you choose Save.", review


def _save_portfolio(post: Post, form: dict[str, str]) -> str:
    document, digest, revision = _document(form.get("document", "")), form.get("digest", ""), form.get("revision", "")
    answer = None
    if document is not None and _SHA256.match(digest) and _REVISION.match(revision):
        answer = post(f"{PORTFOLIO_SAVED_PATH}?revision={revision}&review={digest}", document)
    if not isinstance(answer, dict) or not isinstance(answer.get("preview"), dict):
        return "Not saved: the Core refused it. The preview may be out of date or Finance may be off. Preview again."
    return "Snapshot saved."


def finance_page(
    summary: dict[str, Any] | None,
    notice: str = "",
    *,
    can_write: bool = False,
    reconciliation: dict[str, Any] | None = None,
    statement: dict[str, Any] | None = None,
    alerts: str = "",
    portfolio: str = "",
) -> bytes:
    parts = [_notice(notice), alerts]
    if summary is None:
        parts.append(NOT_CONNECTED)
    else:
        state = _STATES.get(summary.get("state", ""), "Unknown")
        parts.append(
            f"<p>{_text(state)}. Currency: {_text(summary.get('currency', ''))}. Transactions: {_text(summary.get('transaction_count', 0))}. Figures are computed by code on this computer.</p>"
        )
        for key, title in _SECTIONS:
            items = summary.get(key)
            if isinstance(items, list) and items:
                opens = summary.get("currency", "") if can_write and key in ("cash_flow", "months") else None
                parts.append(f"<h2>{_text(title)}</h2><table><tbody>{_rows(items, opens)}</tbody></table>")
        parts.append(_statement_checks(summary.get("statements")))
        records = [r for r in summary.get("duplicate_records") or [] if isinstance(r, dict)]
        parts.append(_duplicates(summary.get("possible_duplicates")))
        if can_write:
            parts.append(_confirm_forms(summary.get("possible_duplicates"), records))
        parts.append(_confirmed(records))
        if can_write:
            parts.append(_forms())
        parts.append(_reconciliation(reconciliation))
        parts.append(_statement_receipt(statement))
        parts.append(portfolio)
        if can_write and summary.get("state") in ("ready", "empty"):
            parts.append(ask_form("finance"))
    body = "".join(parts)
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Finance</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('finance')}<h1>Finance</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def finance_summary(fetch: Fetch | None) -> dict[str, Any] | None:
    if fetch is None:
        return None
    reply = fetch(SUMMARY_PATH)
    if not isinstance(reply, dict) or "state" not in reply or "computed_by_code" not in reply:
        return None
    return reply


def _text_field(value: str, limit: int) -> str | None:
    cleaned = " ".join(value.split())
    if not cleaned or len(cleaned) > limit or _TEXT_CONTROL.search(cleaned):
        return None
    return cleaned


def _entry_body(form: dict[str, str], today: date) -> dict[str, Any] | None:
    try:
        day = date.fromisoformat(form.get("date", ""))
    except ValueError:
        return None
    amount = form.get("amount", "").strip()
    if _WHOLE.match(amount):
        amount += ".00"
    elif _ONE_PLACE.match(amount):
        amount += "0"
    description = _text_field(form.get("description", ""), 120)
    category = _text_field(form.get("category", ""), 60)
    identity = form.get("id", "")
    currency = form.get("currency", "").strip()
    kind = form.get("kind", "")
    if (
        day > today
        or day.isoformat() != form.get("date")
        or not _AMOUNT.match(amount)
        or Decimal(amount) <= 0
        or not _ID.match(identity)
        or not _CURRENCY.match(currency)
        or kind not in KINDS
        or description is None
        or category is None
    ):
        return None
    return {"id": identity, "date": day.isoformat(), "amount": amount, "currency": currency, "kind": kind, "category": category, "description": description}


def _saved(answer: dict[str, Any] | None, expected: str, identity: str) -> str | None:
    """The Core's receipt status when it names this record, else None (refused, or not the record asked for)."""
    if not isinstance(answer, dict) or answer.get("id") != identity or answer.get("status") not in expected.split("|"):
        return None
    return str(answer["status"])


def _page(
    post: Post | None,
    fetch: Fetch | None,
    notice: str = "",
    reconciliation: dict[str, Any] | None = None,
    statement: dict[str, Any] | None = None,
    review: dict[str, str] | None = None,
    panels: Fetch | None = None,
) -> bytes:
    if post is None or fetch is None:
        return finance_page(None, SIGN_IN)
    return finance_screen(fetch, notice, can_write=True, reconciliation=reconciliation, statement=statement, review=review, panels=panels)


def finance_screen(
    fetch: Fetch | None,
    notice: str = "",
    *,
    can_write: bool = False,
    reconciliation: dict[str, Any] | None = None,
    statement: dict[str, Any] | None = None,
    review: dict[str, str] | None = None,
    panels: Fetch | None = None,
) -> bytes:
    """The Finance page from the Core's current answers: the summary and, when `panels` reads them, the watcher's notices and the portfolio panel."""
    return finance_page(
        finance_summary(fetch),
        notice,
        can_write=can_write,
        reconciliation=reconciliation,
        statement=statement,
        alerts=watch_notice(panels),
        portfolio=portfolio_panel(panels, can_write=can_write, review=review) if panels is not None else "",
    )


def _month_records(post: Post, form: dict[str, str]) -> tuple[str, dict[str, Any] | None]:
    """UC-017: one signed evidence read for one displayed month and currency line."""
    month, currency, cursor = form.get("month", ""), form.get("currency", ""), form.get("cursor", "")
    if not _MONTH.match(month) or not _CURRENCY.match(currency) or (cursor and not _CURSOR.match(cursor)):
        return "Choose a month from the list. Nothing was read.", None
    answer = post(CORE_MONTH_PATH, {"month": month, "currency": currency, **({"cursor": cursor} if cursor else {})})
    if not isinstance(answer, dict) or "state" not in answer:
        return "The Core did not show the records: check your Finance grant.", None
    return "", answer


def handle_month(path: str, form: dict[str, str], post: Post | None, fetch: Fetch | None, panels: Fetch | None = None) -> tuple[int, bytes]:
    """UC-017: the records behind one line, shown above the Core's current figures."""
    if post is None or fetch is None:
        return 200, _page(None, None)
    notice, evidence = _month_records(post, form)
    portfolio = portfolio_panel(panels, can_write=True) if panels is not None else ""
    shown = _month_evidence(evidence) + watch_notice(panels)
    return 200, finance_page(finance_summary(fetch), notice, can_write=True, alerts=shown, portfolio=portfolio)


def ask_screen(path: str, form: dict[str, str], post: Post, fetch: Fetch) -> bytes:
    """PRD-O02: the Finance page with the Core's answer to one Finance Ask above its current figures."""
    asked = ask_result(ASK_PATHS[path], form, post)
    return finance_page(finance_summary(fetch), can_write=True, alerts=asked + watch_notice(fetch), portfolio=portfolio_panel(fetch, can_write=True))


def _statement_body(form: dict[str, str]) -> dict[str, Any] | None:
    """The Core's OwnerBankStatementImport body, or None when the form is not valid. The file itself is never shown back."""
    fmt, account, currency = form.get("format", ""), form.get("account", ""), form.get("currency", "").strip()
    order = form.get("date_order", "iso") or "iso"
    if fmt not in STATEMENT_FORMATS or not _ACCOUNT.match(account) or not _CURRENCY.match(currency) or order not in DATE_ORDERS:
        return None
    try:
        raw = base64.b64decode(form.get("content_base64", ""), validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > MAX_STATEMENT_BYTES:
        return None
    return {
        "format": fmt,
        "content_base64": base64.b64encode(raw).decode("ascii"),
        "account": account,
        "currency": currency,
        "date_order": order,
    }


def _statement_answer(answer: object) -> dict[str, Any] | None:
    """The Core's receipt only when it has every count as a whole number and a list of skips, else None."""
    if not isinstance(answer, dict) or not isinstance(answer.get("skipped"), list):
        return None
    counts = [answer.get(key) for key in ("rows", "added", "already_saved")]
    if not all(isinstance(c, int) and not isinstance(c, bool) and c >= 0 for c in counts):
        return None
    return {"added": counts[1], "already_saved": counts[2], "skipped": answer["skipped"], "rows": counts[0]}


def _import_statement(post: Post, form: dict[str, str]) -> tuple[str, dict[str, Any] | None]:
    body = _statement_body(form)
    if body is None:
        return "That statement is not valid, so nothing was saved. Check the format, account label, currency and file, then try again.", None
    receipt = _statement_answer(post(BANK_STATEMENT_PATH, body))
    if receipt is None:
        return _NOT_SAVED, None
    return "Statement imported.", receipt


def _record(post: Post, form: dict[str, str], today: date) -> str:
    body = _entry_body(form, today)
    if body is None:
        return "That entry is not valid, so nothing was saved. Check the fields and try again."
    status = _saved(post(ENTRY_PATH, body), "saved|already_saved", body["id"])
    if status is None:
        return _NOT_SAVED
    return "Saved." if status == "saved" else "Already saved; nothing was added."


def _correct(post: Post, form: dict[str, str], today: date) -> str:
    body = _entry_body(form, today)
    replaces = form.get("replaces", "")
    if body is None or not _ID.match(replaces) or replaces == body["id"]:
        return "That correction is not valid, so nothing was changed. Check the fields and the record id and try again."
    if _saved(post(ENTRY_PATH, body), "saved|already_saved", body["id"]) is None:
        return "Not corrected: the Core refused the new entry, so the old entry is unchanged."
    if _saved(post(REMOVE_PATH, {"id": replaces}), "removed|already_removed", replaces) is None:
        return "The corrected entry was saved, but the old entry could not be removed, so it is still counted. Remove it below."
    return "Corrected. The old entry was removed."


def _remove(post: Post, form: dict[str, str]) -> str:
    identity = form.get("id", "")
    if not _ID.match(identity):
        return "That record id is not valid, so nothing was removed."
    status = _saved(post(REMOVE_PATH, {"id": identity}), "removed|already_removed", identity)
    if status is None:
        return "Not removed: the Core refused it, so the entry is unchanged."
    return "Removed." if status == "removed" else "Already removed."


def _duplicate(post: Post, path: str, form: dict[str, str]) -> str:
    identity = form.get("id", "")
    original = form.get("original", "") if path == "/finance/duplicate" else None
    if not _RECORD_ID.match(identity) or (original is not None and (not _RECORD_ID.match(original) or original == identity)):
        return "Choose two different records. Nothing was changed."
    expected = "cleared|already_cleared" if original is None else "marked|already_marked"
    status = _saved(post(ENTRY_PATH, {"id": identity, "original_id": original}), expected, identity)
    if status is None:
        return "Not changed: the Core refused it. A duplicate must match its original's date, amount, currency, kind and description."
    if original is None:
        return "Both records are counted again."
    return "Duplicate confirmed. Both records are kept and the repeat is no longer counted."


def handle_duplicate(path: str, form: dict[str, str], post: Post | None, fetch: Fetch | None, panels: Fetch | None = None) -> tuple[int, bytes]:
    """UC-L23: one duplicate confirmation or its undo, then the page with the Core's recalculated summary."""
    if post is None or fetch is None:
        return 200, _page(None, None)
    return 200, _page(post, fetch, _duplicate(post, path, form), panels=panels)


def _reconcile(post: Post, raw: str) -> tuple[str, dict[str, Any] | None]:
    try:
        lists = json.loads(raw) if len(raw.encode("utf-8")) <= MAX_LISTS_BYTES else None
    except ValueError:
        lists = None
    if not isinstance(lists, dict) or set(lists) != {"statement", "ledger"}:
        return "The statement and ledger lists are not valid JSON, so nothing was reconciled.", None
    answer = post(RECONCILE_PATH, lists)
    if not isinstance(answer, dict) or not {"matched", "only_statement", "only_ledger", "ambiguous"} <= set(answer):
        return "The Core did not reconcile the lists, so nothing was reconciled.", None
    return "Reconciled.", answer


def handle_portfolio(path: str, form: dict[str, str], post: Post | None, fetch: Fetch | None, panels: Fetch | None = None) -> tuple[int, bytes]:
    """FIN-05: preview the pasted snapshot, or save the reviewed one, then the page with the Core's answer."""
    if post is None or fetch is None:
        return 200, _page(None, None)
    if path == "/finance/portfolio/save":
        return 200, _page(post, fetch, _save_portfolio(post, form), panels=panels)
    notice, review = _preview_portfolio(post, fetch, form.get("snapshot", ""))
    return 200, _page(post, fetch, notice, review=review, panels=panels)


def handle(
    path: str,
    form: dict[str, str],
    post: Post | None,
    fetch: Fetch | None,
    today: date | None = None,
    panels: Fetch | None = None,
) -> tuple[int, bytes]:
    """A POST from the Finance page: validated here, then one or two signed Core calls, then the page with the Core's answer."""
    if path in DUPLICATE_PATHS | PORTFOLIO_PATHS | MONTH_PATHS:
        other = handle_month if path == MONTH_PATH else handle_duplicate if path in DUPLICATE_PATHS else handle_portfolio
        return other(path, form, post, fetch, panels)
    if path not in POST_PATHS:
        return 404, b"Not found"
    if post is None or fetch is None:
        return 200, _page(None, None)
    today = today or datetime.now().astimezone().date()
    if path == "/finance/reconcile":
        notice, answer = _reconcile(post, form.get("lists", ""))
        return 200, _page(post, fetch, notice, answer, panels=panels)
    if path == STATEMENT_PATH:
        notice, receipt = _import_statement(post, form)
        return 200, _page(post, fetch, notice, statement=receipt, panels=panels)
    if path == "/finance/entry":
        notice = _record(post, form, today)
    elif path == "/finance/edit":
        notice = _correct(post, form, today)
    else:
        notice = _remove(post, form)
    return 200, _page(post, fetch, notice, panels=panels)
