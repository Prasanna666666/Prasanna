"""The Finance review page (SCR-04, UC-017): what needs the owner's eye, the records and document lines behind it, and a plan they can change.

The Core prepares every exception, match and figure (`/v1/finance/review`) and saves every decision (`/v1/finance/review/decide`); this page only shows
them and sends the owner's choices. Nothing has to be typed or pasted: receipts, invoices and contracts are the owner's own documents, and records come
from their statements and entries. Nothing is merged, deleted, paid or traded. Private values travel in POST bodies, never in the address bar.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from atlas_finance_web import _PAGE_CSS, _bars, _notice, _number, _table, _text
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS

Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]

ROUTE = "/finance/review"
DECIDE = "/finance/review/decide"
SOURCE = "/finance/review/source"
POST_PATHS = frozenset({ROUTE, DECIDE, SOURCE})
CORE_REVIEW = "/v1/finance/review"
CORE_DECIDE = "/v1/finance/review/decide"
CORE_SOURCE = "/v1/finance/review/source"

_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CURRENCY = re.compile(r"[A-Z]{3}")
_AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,6})?")
_SIGNED = re.compile(r"-?(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,6})?")
_MONTHS = re.compile(r"[1-9][0-9]{0,2}")
MAX_MONTHS = 120
_PRESETS = {"month": "This month", "quarter": "Last 90 days", "year": "This year", "all": "All dates"}
_KINDS = {
    "duplicate": "Possible repeat",
    "unusual": "Unusual charge",
    "statement": "Statement does not add up",
    "bill": "Planned bill",
    "receipt": "Receipt",
    "invoice": "Invoice",
    "contract": "Contract",
}
_SOURCES = {"entered": "Entered by you", "bank_statement": "Bank statement", "earlier_app": "Earlier Atlas app", "record": "Finance record"}
_WHY = {"same_payee": "same payee", "same_amount": "same amount", "near_date": "close in date"}
_REASONS = {
    "looks_repeated": "These records have the same date, amount and payee. Both are still counted.",
    "larger_than_usual": "More than three times what is usual for this category.",
    "statement_difference": "The recorded entries do not reach the closing balance on the statement.",
    "no_payment_recorded": "No recorded payment has this payee, amount and date.",
    "one_possible_payment": "One recorded payment fits. Confirm it.",
    "several_possible_payments": "More than one recorded payment fits, so none was chosen for you.",
    "months_missing": "Payments were found, but not for every month the records cover.",
    "evidence_changed": "The document or the payment changed after you decided. Please look again.",
    "matched_exactly": "Matched by code: the only payment with this payee and amount on the same day.",
    "overlapping_contracts": "Two contracts cover this payment, so Atlas counts it for neither until you decide which one it belongs to.",
    "confirmed_by_owner": "You confirmed this payment.",
    "repeat_confirmed": "You confirmed the first record repeats the second. Both are kept and it is counted once.",
    "kept_separate": "You said these are separate purchases. Both are counted.",
    "expected": "You said this charge is expected.",
    "no_payment_expected": "You said no recorded payment is expected.",
}
_SETTLE = {"duplicate": "Separate purchases: count both", "unusual": "This is expected"}
_CSS_REVIEW = """
.rev-list{display:grid;gap:14px;margin:12px 0}
.rev-list>li{margin:0}
.rev-head{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:baseline}
.rev-head h3{margin:0}
.rev-head b{font-size:1.15rem;font-variant-numeric:tabular-nums}
.rev-kind{color:var(--accent);font-size:.84rem;font-weight:650;margin:0}
.rev-acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.rev-acts form{margin:0}
.rev-pay{display:grid;gap:8px;margin:10px 0}
.rev-pay>li{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:center;border:1px solid var(--line);border-radius:var(--radius-s);padding:10px 14px;margin:0}
.rev-pay form{margin:0}
.rev-list td:first-child{white-space:nowrap}
"""


def _hidden(values: dict[str, str]) -> str:
    return "".join(f"<input type='hidden' name='{_text(k)}' value='{_text(v)}'>" for k, v in values.items())


def _many(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _money(amount: object, currency: object) -> str:
    return f"{_text(amount)} {_text(currency)}"


def _records(rows: list[dict[str, Any]]) -> str:
    heads = ("Date", "Payee", "Amount", "Category", "Where it came from", "Record id")
    return _table(
        heads,
        [
            (r["date"], r["payee"] or "not recorded", f"{'+' if r['kind'] == 'income' else ''}{r['amount']} {r['currency']}", r["category"], _SOURCES[r["source"]], r["record_id"])
            for r in rows
        ],
    )  # fmt: skip


def _source_detail(item: dict[str, Any]) -> str:
    """The evidence itself: the document's own lines and every record the exception rests on."""
    document, parts = item.get("document"), []
    if document:
        numbers = document.get("lines") or [None] * len(document["quotes"])
        lines = "".join(f"<li class='quote'>{'line ' + _text(n) + ': ' if n else ''}{_text(q)}</li>" for n, q in zip(numbers, document["quotes"], strict=True))
        cut = " Some lines are cut to 200 characters." if document.get("excerpt_truncated") else ""
        parts.append(
            f"<p>Read from <strong>{_text(document['name'])}</strong>, document version {_text(document['version'][:12])}:</p><ul>{lines}</ul>"
            f"<p><small>The lines are shown whitespace-normalised, not as the file's bytes.{cut}</small></p>"
            f"<form method='post' action='{SOURCE}'>"
            + _hidden({"source_id": document["source_id"], "version": document["version"]})
            + "<button class='ghost' type='submit'>Open checked original evidence</button></form>"
        )
    if item.get("overlaps"):
        rows = "".join(
            f"<li>{_text(o['date'])}, <strong>{_text(o['payee'] or 'payee not recorded')}</strong>, {_money(o['amount'], o['currency'])}, in "
            + _text(", ".join(d["name"] for d in o["claimed_by"]))
            for o in item["overlaps"]
        )
        parts.append(f"<p>Covered by more than one contract:</p><ul>{rows}</ul>")
    if item["records"]:
        parts.append(_records(item["records"]))
    if item.get("more_records"):
        parts.append(f"<p>{_text(item['more_records'])} more records are not listed here.</p>")
    if not parts:
        parts.append(f"<p>Your planned bill of {_text(item['date'])} on the Finance page. No payment is recorded for it.</p>")
    return f"<details><summary>Show the sources</summary>{''.join(parts)}</details>"


def _facts(item: dict[str, Any]) -> list[str]:
    unit, facts = item["currency"], [_REASONS[item["reason"]]]
    if item["kind"] == "contract":
        term = f"from {item['date']}" + (f" to {item['ends']}" if item.get("ends") else ", no end date stated")
        facts.append(f"{item['amount']} {unit} every month, {term}.")
    if "typical" in item:
        facts.append(f"Usual amount: {item['typical']} {unit}.")
    if item["kind"] == "statement":
        facts.append(
            f"For {item['period_start']} to {item['date']} the records reach {item['expected']} {unit}; the statement says {item['amount']} {unit}. "
            f"Difference: {item['difference']} {unit}. An entry may be missing or in another account."
        )
    elif _number(item.get("difference")):
        facts.append(f"The recorded payment differs from the document by {item['difference']} {unit}.")
    if item.get("missing_months"):
        more = f" and {item['more_missing_months']} earlier" if item.get("more_missing_months") else ""
        facts.append(f"No payment recorded for {', '.join(item['missing_months'])}{more}.")
    if item.get("date_kind") == "due_date":
        facts.append(
            f"{item['paid_on']} is the date the invoice says it was paid."
            if item.get("paid_on")
            else "The date shown is the due date. The invoice states no payment date."
        )
    if item["kind"] == "bill" and item["reason"] == "no_payment_recorded":
        facts.append("When a payment with this payee, amount and date is recorded, you can confirm it here.")
    return facts


def _act(item: dict[str, Any], kept: dict[str, str], decision: str, label: str, **chosen: str) -> str:
    values = {**kept, "id": item["id"], "review": item["review"], "decision": decision, **chosen}
    return f"<form method='post' action='{DECIDE}'>{_hidden(values)}<button type='submit'>{_text(label)}</button></form>"


def _repeat_forms(item: dict[str, Any], kept: dict[str, str]) -> str:
    """One button per record that could be the repeat. A bank statement's own record is kept as the original when there is one."""
    rows = item["records"]
    original = next((r for r in rows if r["source"] == "bank_statement"), rows[0])
    others = [r for r in rows if r is not original]
    if len(others) == 1:
        return _act(item, kept, "repeat", "Same purchase: count once", record_id=others[0]["record_id"], original_id=original["record_id"])
    return "".join(
        _act(item, kept, "repeat", f"Record {number} is a repeat", record_id=r["record_id"], original_id=original["record_id"])
        for number, r in enumerate(rows, 1)
        if r is not original
    )


def _possible(item: dict[str, Any], kept: dict[str, str]) -> str:
    rows = item.get("candidates")
    if not rows or "link" not in item["actions"]:
        return ""
    contract = item["kind"] == "contract"
    label = "Its payments go to this payee" if contract else "This is its payment"
    entries = "".join(
        f"<li><span>{_text(c['date'])}, <strong>{_text(c['payee'] or 'payee not recorded')}</strong>, {_money(c['amount'], c['currency'])} "
        f"<small>{_text(', '.join(_WHY[w] for w in c['why']))}{'' if not _number(c['difference']) else '; differs by ' + _text(c['difference'])}</small></span>"
        + _act(item, kept, "link", label, record_id=c["record_id"])
        + "</li>"
        for c in rows
    )
    listed = f"<ul class='rev-pay'>{entries}</ul>"
    if item["state"] in ("matched", "confirmed"):
        return f"<details><summary>Choose a different payment</summary>{listed}</details>"
    if item["records"]:
        return f"<details><summary>Confirm or change who it is paid to</summary>{listed}</details>"
    return f"<p>Possible payments:</p>{listed}"


def _undo_label(item: dict[str, Any]) -> str:
    if item["kind"] == "duplicate":
        return "Not a repeat: count both" if item["state"] == "confirmed" else "Look at this again"
    return "Look at this again" if item["state"] == "settled" else "Not its payment"


def _item(item: dict[str, Any], kept: dict[str, str]) -> str:
    actions = item["actions"]
    buttons = _repeat_forms(item, kept) if "repeat" in actions else ""
    if "settle" in actions:
        buttons += _act(item, kept, "settle", _SETTLE.get(item["kind"], "No payment expected"))
    if "reopen" in actions:
        buttons += _act(item, kept, "reopen", _undo_label(item))
    title = item.get("payee") or (item.get("document") or {}).get("name") or "Account statement"
    due = "due " if item["kind"] in ("bill", "invoice") else ""
    facts = "".join(f"<p>{_text(fact)}</p>" for fact in _facts(item))
    return (
        f"<li class='card'><p class='rev-kind'>{_text(_KINDS[item['kind']])}, {due}{_text(item['date'])}</p>"
        f"<div class='rev-head'><h3>{_text(title)}</h3><b>{_money(item['amount'], item['currency'])}</b></div>{facts}{_possible(item, kept)}"
        + (f"<div class='rev-acts'>{buttons}</div>" if buttons else "")
        + _source_detail(item)
        + "</li>"
    )


def _exceptions(view: dict[str, Any], kept: dict[str, str]) -> str:
    items, count = view["exceptions"], view["exception_count"]
    elsewhere = view["exceptions_everywhere"] - count
    body = (
        f"<ul class='rev-list'>{''.join(_item(i, kept) for i in items)}</ul>" if items else "<p>Nothing needs your decision for these dates and currency.</p>"
    )
    if count > len(items):
        body += f"<p>{count - len(items)} more are not shown. Choose shorter dates to see them.</p>"
    if elsewhere > 0:
        body += f"<p>{elsewhere} more outside these dates or this currency.</p>"
    if view["settled"]:
        rows = "".join(_item(i, kept) for i in view["settled"])
        more = view["settled_count"] - len(view["settled"])
        body += (
            f"<details><summary>Settled ({view['settled_count']})</summary><ul class='rev-list'>{rows}</ul>"
            + (f"<p>{more} more are not shown.</p>" if more > 0 else "")
            + "</details>"
        )
    return f"<h2>Needs your decision ({count})</h2>{body}"


PANEL_ITEMS = 5


def cockpit_panel(view: dict[str, Any] | None) -> str:
    """SCR-04: the exceptions Atlas has already prepared, shown on the Finance page itself. Figures and reasons are the Core's; nothing is decided here."""
    if not isinstance(view, dict) or view.get("state") != "ready":
        return ""
    count, items = view["exception_count"], view["exceptions"][:PANEL_ITEMS]
    rows = "".join(
        f"<li><strong>{_text(_KINDS[i['kind']])}</strong>: {_text(i.get('payee') or (i.get('document') or {}).get('name') or 'Account statement')}, "
        f"{_money(i['amount'], i['currency'])}, {_text(i['date'])}</li>"
        for i in items
    )
    body = f"<ul>{rows}</ul>" if rows else "<p>Nothing needs your decision.</p>"
    if count > len(items):
        body += f"<p>{count - len(items)} more.</p>"
    if view["papers"]["state"] == "off":
        body += "<p>Receipts, invoices and contracts were not checked: Atlas may not read your documents.</p>"
    return (
        f"<section id='exceptions'><h2>Prepared for you to check ({_text(count)})</h2>{body}<p><a href='{ROUTE}'>Open the sources and decide</a></p></section>"
    )


def _documents(papers: dict[str, Any]) -> str:
    if papers["state"] == "off":
        return "<p class='notice'>Receipts, invoices and contracts were not checked: Atlas may not read your documents. <a href='/consent'>Change what Atlas may read</a>.</p>"
    text = f"{papers['read']} receipts, invoices and contracts were read from your documents."
    if papers["state"] == "partial":
        text += " Some documents are still being read or could not be opened, so this list may be incomplete."
    unread = "".join(f"<li>{_text(p['name'])} ({_text(p['kind'])})</li>" for p in papers["unread"])
    listed = (
        f"<details><summary>{papers['unread_count']} could not be read clearly</summary><p>Atlas did not find one amount and one date it could be sure of, "
        f"so it did not guess.</p><ul>{unread}</ul></details>"
        if unread
        else ""
    )
    return f"<p>{text}</p>{listed}"


def _balance(balance: dict[str, Any], unit: str) -> str:
    if balance["state"] == "unknown":
        return "Balance not known: no statement gives one"
    if balance["state"] == "several":
        return f"Balance not known: more than one statement ends on {_text(balance['as_of'])}"
    checked = {"adds_up": "the records add up to it", "differs": "the records do not add up to it", "not_checked": "not checked against records"}
    source = f"; statement record {_text(balance['statement_id'])}" if balance.get("statement_id") else ""
    return f"Balance {_money(balance['amount'], unit)} on {_text(balance['as_of'])}, as the statement says; {checked[balance['checked']]}{source}"


def _figures(view: dict[str, Any]) -> str:
    if not view["currencies"]:
        return "<p>No Finance records yet. <a href='/pages/money'>Import a bank statement or add an entry</a>.</p>"
    cards = []
    for c in view["currencies"]:
        unit = c["currency"]
        flows = (("Money in", "income", "one"), ("Money out", "expense", "two"))  # label, record kind, bar colour
        known = [(label, f"{c[key]} {unit}", Decimal(c[key]), css) for label, key, css in flows if c[key] != "unknown"]
        missing = [f"{label} is unknown: there are no {key} records in these dates for {_text(unit)}." for label, key, _css in flows if c[key] == "unknown"]
        bars = _bars(known) if known else ""
        net = "unknown" if c["net"] == "unknown" else _money(c["net"], unit)
        cards.append(
            f"<section class='fin-panel'><h3>{_text(unit)}: net {net}</h3>{bars}{''.join(f'<p>{_text(m)}</p>' for m in missing)}<p>{_balance(c['balance'], unit)}.</p>"
            f"<p><small>{_text(_many(c['count'], 'record'))} in these dates.</small></p></section>"
        )
    listed = _records(view["records"]) if view["records"] else "<p>No records in these dates.</p>"
    if view["record_count"] > len(view["records"]):
        listed += f"<p>The newest {len(view['records'])} of {view['record_count']} are listed. Choose shorter dates to see the others.</p>"
    return (
        f"<div class='fin-panels'>{''.join(cards)}</div><p><small>Currencies are never added together or converted.</small></p>"
        f"<details><summary>Records in these dates ({view['record_count']})</summary>{listed}</details>"
    )


def _filters(view: dict[str, Any], kept: dict[str, str]) -> str:
    options = "<option value=''>All</option>" + "".join(
        f"<option value='{_text(c)}'{' selected' if kept.get('currency') == c else ''}>{_text(c)}</option>" for c in view["known_currencies"]
    )
    presets = "".join(f"<button class='ghost' type='submit' name='preset' value='{key}'>{label}</button>" for key, label in _PRESETS.items())
    return (
        f"<form method='post' action='{ROUTE}' aria-label='Dates and currency'>"
        f"<label>From <input type='date' name='from' value='{_text(kept.get('from', ''))}'></label>"
        f"<label>To <input type='date' name='to' value='{_text(kept.get('to', ''))}'></label>"
        f"<label>Currency <select name='currency'>{options}</select></label><button type='submit'>Show</button>{presets}</form>"
    )


_FIELDS = (  # form name, label, needed, the Core's recorded figure it starts from
    ("income", "Money in each month", True, "income"),
    ("expense", "Money out each month", True, "expense"),
    ("one_off", "One-off cost in the first month", False, None),
    ("starting_balance", "Starting balance", False, "starting_balance"),
    ("income_range", "Money in could differ by", False, "income_spread"),
    ("expense_range", "Money out could differ by", False, "expense_spread"),
    ("months", "Months ahead", True, None),
)


def _basis(baseline: dict[str, Any]) -> str:
    unit, count = baseline["currency"], baseline["months"]
    if not count:
        return f"There is no finished month of {_text(unit)} records in these dates, so the boxes start empty."
    money_in = (
        f"Money in is the middle month ({_text(baseline['income_month'])})"
        if "income" in baseline
        else "Money in is unknown: no finished month has an income record"
    )
    money_out = (
        f"money out the middle month ({_text(baseline['expense_month'])})"
        if "expense" in baseline
        else "money out is unknown: no finished month has an expense record"
    )
    text = f"The boxes start from your own records: {_text(_many(count, 'finished month'))} of {_text(unit)}. {money_in} and {money_out}"
    text += (
        ". One month cannot show how much amounts vary, so the ranges are empty."
        if count == 1
        else "; the ranges are how far your other months were from them."
    )
    if 1 < count < 3:  # noqa: PLR2004 - fewer than three months say little about what is usual
        text += " So few months say little about what is usual."
    if baseline.get("months_without_records"):
        text += f" {_text(baseline['months_without_records'])} months in between have no records and were left out."
    if "starting_balance" in baseline:
        text += f" The starting balance is from your statement of {_text(baseline['balance_as_of'])}."
    else:
        text += " No statement gives a balance, so the starting balance is unknown."
    return text


def _scenario_form(baseline: dict[str, Any], kept: dict[str, str], typed: dict[str, str]) -> str:
    unit = baseline["currency"]
    mine = typed if typed.get("plan_currency") == unit else {}
    fields = []
    for name, label, needed, start in _FIELDS:
        default = "12" if name == "months" else str(baseline.get(start, "")) if start else ""
        value = mine.get(name, default)
        extra = "inputmode='numeric'" if name == "months" else "inputmode='decimal'"
        label_unit = "" if name == "months" else f" ({unit})"
        fields.append(
            f"<label>{_text(label + label_unit)} <input name='{name}' {extra} maxlength='20'{' required' if needed else ''} value='{_text(value)}'></label>"
        )
    return (
        f"<p>{_basis(baseline)}</p><form method='post' action='{ROUTE}#plan-{_text(unit)}'>{_hidden({**kept, 'plan_currency': unit})}{''.join(fields)}"
        "<button type='submit'>Recalculate</button></form>"
    )


_CASES = {"low": "Low case", "expected": "Your assumptions", "high": "High case"}


def _scenario_result(plan: dict[str, Any]) -> str:
    unit, months = plan["currency"], plan["months"]
    rows = []
    for case in plan["cases"]:
        ending = f"{case['ending_balance']} {unit}" if "ending_balance" in case else "not known"
        below = f"month {case['below_zero_in_month']}" if "below_zero_in_month" in case else ("no" if plan["balance"] == "given" else "not known")
        rows.append((_CASES[case["case"]], f"{case['net_per_month']} {unit}", f"{case['change']} {unit}", ending, below))
    shown = [(_CASES[c["case"]], f"{c['change']} {unit}", Decimal(c["change"]), "one" if c["case"] == "expected" else "two") for c in plan["cases"]]
    notes = []
    if "difference" in plan:
        notes.append(
            f"Your middle recorded months repeated would change it by {plan['recorded_change']} {unit}; your assumptions differ from that by {plan['difference']} {unit}."
        )
    if plan["range"] == "not_given":
        notes.append("The uncertainty is unknown: give both ranges to see a low and a high case.")
    else:
        notes.append("The low and high cases are the ends of the ranges you gave, every month. Real months can fall outside them.")
    if plan["balance"] == "unknown":
        notes.append("Without a starting balance, the ending balance stays unknown.")
    notes.append("Every month is assumed to be the same. This is arithmetic on your assumptions, not a forecast or advice.")
    return (
        f"<div role='status'><h3>After {_text(_many(months, 'month'))}</h3>"
        + _table(("Case", "Net each month", "Change in total", "Ending balance", "Falls below zero"), rows)
        + _bars(shown)
        + "".join(f"<p><small>{_text(n)}</small></p>" for n in notes)
        + "</div>"
    )


def _plans(view: dict[str, Any], kept: dict[str, str], typed: dict[str, str]) -> str:
    panels = []
    for baseline in view["baselines"]:
        unit = baseline["currency"]
        plan = view.get("scenario")
        result = _scenario_result(plan) if plan and plan["currency"] == unit else ""
        panels.append(f"<section class='fin-panel' id='plan-{_text(unit)}'><h3>{_text(unit)}</h3>{_scenario_form(baseline, kept, typed)}{result}</section>")
    if not panels:
        return ""
    return (
        f"<h2>Plan ahead</h2><p>Change any figure and recalculate. Exact decimals, computed by code. Nothing is saved, paid or invested.</p>{''.join(panels)}"
    )


def page(view: dict[str, Any] | None, kept: dict[str, str], notice: str = "", typed: dict[str, str] | None = None) -> bytes:
    """Render the finance review page for the given view, keeping values the user typed."""
    if view is None:
        body = empty_state(
            "Finance review is not available",
            "It needs the running Core and your permission to read Finance. Nothing was read.",
            "/consent",
            "What Atlas may read",
        )
    elif view["state"] != "ready":
        body = empty_state(
            "The Finance records do not agree with each other",
            f"No figure is shown until they do ({_text(view.get('code', 'unknown'))}). Check confirmed repeats and budgets on the Finance page.",
            "/pages/money",
            "Open Finance",
        )
    else:
        body = (
            _filters(view, kept)
            + _exceptions(view, kept)
            + _documents(view["papers"])
            + "<h2>Money by currency</h2>"
            + _figures(view)
            + _plans(view, kept, typed or {})
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Finance review</title><style>" + _CSS + _PAGE_CSS + _CSS_REVIEW + "</style></head><body>" + open_shell("finance")
        + "<div class='content-head'><h1>Review your money</h1><p class='lead'>Atlas checks your records and documents. You decide. Nothing is merged, deleted or paid. "
        "<a href='/pages/money'>Back to Finance</a></p></div>"
        + _notice(notice) + body + close_shell() + "</body></html>"
    ).encode()  # fmt: skip


def _is_day(text: str) -> bool:
    try:
        return bool(_DAY.fullmatch(text)) and date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def _chosen(form: dict[str, str], today: date) -> tuple[dict[str, str], str]:
    """The dates and currency to show. A preset wins over the boxes; a value that is not valid shows everything and says so."""
    currency = form.get("currency", "")
    kept = {"currency": currency} if _CURRENCY.fullmatch(currency) else {}
    starts = {"month": today.replace(day=1), "quarter": today - timedelta(days=89), "year": today.replace(month=1, day=1)}
    preset = form.get("preset", "")
    if preset in starts:
        return {**kept, "from": starts[preset].isoformat(), "to": today.isoformat()}, ""
    days = {name: form[name] for name in ("from", "to") if form.get(name)} if preset != "all" else {}
    bad = any(not _is_day(d) for d in days.values()) or days.get("from", "") > days.get("to", "9999-12-31")
    return (kept, "Those dates are not valid, so all dates are shown.") if bad else ({**kept, **days}, "")


def _assumptions(form: dict[str, str]) -> dict[str, Any] | None:
    """The scenario the Core is asked for, or None when a figure is not a plain decimal. An empty optional box is unknown, not zero."""
    out: dict[str, Any] = {"currency": form["plan_currency"]}
    for name, _, needed, _ in _FIELDS:
        value = form.get(name, "").strip()
        if not value and not needed:
            continue
        pattern = _MONTHS if name == "months" else _SIGNED if name == "starting_balance" else _AMOUNT
        if not pattern.fullmatch(value):
            return None
        out[name] = int(value) if name == "months" else value
    return out if out["months"] <= MAX_MONTHS and _CURRENCY.fullmatch(out["currency"]) else None


_DONE = {
    "repeat": "Saved. The purchase is counted once and both records are kept.",
    "link": "Saved. The payment is linked.",
    "settle": "Saved.",
    "reopen": "Taken back. It is open for your decision again.",
}


def _decide(form: dict[str, str], post: Post) -> str:
    body = {name: form[name] for name in ("id", "review", "decision", "record_id", "original_id") if form.get(name)}
    answer = post(CORE_DECIDE, body)
    if not isinstance(answer, dict) or answer.get("id") != body.get("id") or answer.get("decision") not in _DONE:
        return "Not saved. The records or documents changed, or permission was withdrawn. This is the current list."
    return _DONE[str(answer["decision"])]


def _source_page(result: dict[str, Any] | None) -> bytes:
    if result is None:
        body = "<p role='alert'>Original evidence unavailable: the source changed, could not be opened, or is no longer permitted. No old text is shown.</p>"
    else:
        rows = "".join(
            f"<section class='card'><h3>Line {_text(row['number'])}</h3>"
            f"<pre style='white-space:pre-wrap;overflow-wrap:anywhere'>{_text(row['text'])}</pre>"
            + ("<p>Line truncated at the display limit.</p>" if row["truncated"] else "")
            + "</section>"
            for row in result["lines"]
        )
        body = (
            f"<p><strong>Original locator:</strong> {_text(result['path'])}</p>"
            f"<p><strong>Checked text version:</strong> <code>{_text(result['version'])}</code></p>"
            "<p>The selected original still matches the indexed bytes. These are the exact extracted or reviewed lines used by Finance, "
            "including whitespace; not a native rendering of the file.</p>" + rows
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Finance source</title><style>" + _CSS + _PAGE_CSS + "</style></head><body>" + open_shell("finance")
        + "<div class='content-head'><h1>Original finance evidence</h1><p><a href='/finance/review'>Back to review</a></p></div>"
        + body + close_shell() + "</body></html>"
    ).encode()  # fmt: skip


def handle(path: str, form: dict[str, str], post: Post | None, today: date) -> bytes:
    """One view of the page; for a decision, the Core saves it first and the page then shows what the Core now says."""
    if path == SOURCE:
        ident, version = form.get("source_id", ""), form.get("version", "")
        result = post(CORE_SOURCE, {"source_id": ident, "version": version}) if post is not None and ident and version else None
        return _source_page(result)
    if post is None:
        return page(None, {})
    kept, notice = _chosen(form, today)
    if path == DECIDE:
        notice = _decide(form, post)
    asked: dict[str, Any] = dict(kept)
    if form.get("plan_currency"):
        plan = _assumptions(form)
        if plan is None:
            notice = f"Give plain amounts such as 1250.50 and 1 to {MAX_MONTHS} months. Nothing was calculated."
        else:
            asked["scenario"] = plan
    return page(post(CORE_REVIEW, asked), kept, notice, form)
