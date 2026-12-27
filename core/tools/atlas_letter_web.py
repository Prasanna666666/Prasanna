"""The website's official-letter page (UC-025): read a pasted letter, confirm a local admin record, see the renewal and an evidence draft.

The reading, the proposal, the renewal date and the form draft are the Core's own pure functions (`atlas_core.official_letter`), so every reference,
date and amount shown is quoted with the line it came from and none is produced by a model. Reading saves nothing. The only writes are the Core's
signed `admin.create` and `admin.edit` (the renewal schedule) actions, each sent only when the owner presses its button. Saved letters are listed and
reopened from the owner's admin records. Nothing is ever sent or submitted. Letter text travels in POST bodies, never in the address bar (which carries
only a record's id), and everything shown is escaped.
"""

from __future__ import annotations

import html
import re
import uuid
from datetime import date
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS
from atlas_style import field_error, field_error_attributes

from atlas_core.errors import CoreError
from atlas_core.official_letter import MAX_LETTER_CHARS, Reading, admin_proposal, form_draft, next_renewal, read_letter

ROUTE = "/letters"
POST_PATHS = frozenset({"/letters/read", "/letters/confirm", "/letters/renewal", "/letters/renewal/save"})
RECORDS_PATH = "/v1/records/admin"  # the owner's admin records, first page (newest first)
MAX_FORM_BYTES = 400_000  # a letter of MAX_LETTER_CHARS, percent-encoded
ISSUER_LIMIT, REFERENCE_LIMIT, EVIDENCE_LIMIT = 120, 60, 1500
EVIDENCE_NOTE_ROOM = 100  # room kept for the line saying how many quoted lines did not fit
NONCE = re.compile(r"[0-9a-f]{32}\Z")
RECORD_ID = re.compile(r"letter-[0-9a-f]{24}\Z")
DRAFT_FIELDS = ["issuer", "reference", "due_on"]
MAX_PAGES = 20  # record pages followed to list saved letters; more than that is marked partial
FIELD_NAMES = {"issuer": "Issuer", "reference": "Reference", "due_on": "Deadline", "status": "Status"}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _hidden(values: dict[str, str]) -> str:
    return "".join(f"<input type='hidden' name='{_e(k)}' value='{_e(v)}'>" for k, v in values.items())


def _document(body: str, notice: str = "") -> bytes:
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    head = "<div class='content-head'><h1>Read a letter</h1><p class='lead'>Nothing is saved until you confirm it, and nothing is ever sent.</p></div>"
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas letter</title><style>" + _CSS + "</style></head><body>" + open_shell("home") + head + alert + body + close_shell() + "</body></html>"
    ).encode()


def _letter_form(issuer: str = "", letter: str = "") -> str:
    return (
        "<form method='post' action='/letters/read' class='card'>"
        f"<p><label>Who sent it<br><input name='issuer' size='50' maxlength='{ISSUER_LIMIT}' required value='{_e(issuer)}'></label></p>"
        f"<p><label>The letter's text<br><textarea name='letter' rows='14' cols='80' maxlength='{MAX_LETTER_CHARS}' required>\n{_e(letter)}</textarea></label></p>"
        "<p><button class='btn' type='submit'>Read it</button></p></form>"
    )


def _records(link: Any) -> tuple[list[dict[str, Any]], bool] | None:
    """The owner's admin records that came from this page, and whether every page was read. None when the Core did not answer."""
    path, found = RECORDS_PATH, []
    for _ in range(MAX_PAGES):
        listed = link.fetch(path)
        if not isinstance(listed, dict) or not isinstance(listed.get("records"), list):
            return None
        found += [{**r, "record_id": r["id"]} for r in listed["records"] if isinstance(r, dict) and RECORD_ID.fullmatch(str(r.get("id")))]
        if not listed.get("next_cursor"):
            return found, True
        path = f"{RECORDS_PATH}?cursor={listed['next_cursor']}"
    return found, False


def _saved_record(link: Any, record_id: str) -> dict[str, Any] | None:
    read = _records(link) if RECORD_ID.fullmatch(record_id) else None
    return next((r for r in read[0] if r["record_id"] == record_id), None) if read else None


def _saved_list(link: Any) -> str:
    read = _records(link)
    if read is None:
        return "<p role='alert'>Saved letters could not be read.</p>"
    records, complete = read
    items = []
    for record in records:
        fields = record.get("fields") or {}
        renewal = f" Next renewal: {_e(fields['renewal_on'])}." if fields.get("renewal_on") else ""
        items.append(
            f"<li><a href='{ROUTE}?record={_e(record['record_id'])}'>{_e(fields.get('issuer') or record.get('title'))}</a>. "
            f"Reference: {_e(fields.get('reference') or 'not set')}. Deadline: {_e(fields.get('due_on') or 'not set')}.{renewal}</li>"
        )
    listed = f"<ul>{''.join(items)}</ul>" if items else "<p>No letter has been saved.</p>"
    partial = (
        ""
        if complete
        else f"<p role='status'><strong>Partial list:</strong> not every record was read. Only the {MAX_PAGES} newest record pages were read; "
        "older saved letters stay saved but are not listed here.</p>"
    )
    return f"<section class='card'><h2>Saved letters</h2>{partial}{listed}</section>"


def page(link: Any, record_id: str = "", notice: str = "") -> bytes:
    """The start page with the saved letters, or one saved letter reopened by its id."""
    if link is None:
        return _document("<p role='alert'>The Core is not connected: a letter can be read, but no record can be saved.</p>" + _letter_form(), notice)
    if record_id:
        record = _saved_record(link, record_id)
        if record is not None:
            return _document(f"<p><a href='{ROUTE}'>All saved letters</a></p>" + _record_view(record), notice)
        notice = "That record could not be read."
    return _document(_letter_form() + _saved_list(link), notice)


def _money(amount: dict[str, Any]) -> str:
    return f"{amount['currency']} {amount['minor'] // 100}.{amount['minor'] % 100:02d}"


def _cited(line: str) -> str:
    return f"<br><span class='muted'>Cited line:</span> <q>{_e(line)}</q>"


def _list(title: str, items: list[str], none: str) -> str:
    return f"<h3>{_e(title)}</h3>" + (f"<ul>{''.join(f'<li>{item}</li>' for item in items)}</ul>" if items else f"<p>{_e(none)}</p>")


def _date_item(found: dict[str, Any]) -> str:
    if found["ambiguous"]:
        shown = f"<strong>{_e(found['text'])}</strong> is ambiguous (could be {_e(' or '.join(found['could_be']))}); it is not used as a deadline."
    else:
        shown = f"<strong>{_e(found['date'])}</strong>" + (" (on a line that sets a deadline)" if found["deadline_line"] else "")
    return shown + _cited(found["line"])


def _explanation(reading: Reading) -> str:
    deadline = reading.deadline
    top = (
        f"<p><strong>Deadline: {_e(deadline['date'])}</strong>{_cited(deadline['line'])}</p>"
        if deadline
        else "<p><strong>Deadline: none found.</strong> No unambiguous date stands on a line that sets one.</p>"
    )
    return (
        "<section class='card'><h2>What the letter says</h2>"
        + top
        + _list("References", [f"<strong>{_e(r['reference'])}</strong>{_cited(r['line'])}" for r in reading.references], "No reference found.")
        + _list("Amounts", [f"<strong>{_e(_money(a))}</strong>{_cited(a['line'])}" for a in reading.amounts], "No amount found.")
        + _list("Dates", [_date_item(d) for d in reading.dates], "No date found.")
        + _list("What it asks of you", [f"<q>{_e(line)}</q>" for line in reading.asks], "No request found.")
        + "</section>"
    )


def _evidence(reading: Reading) -> str:
    """The evidence draft stored with the record: only quoted values and the lines they came from."""
    lines = [f'Reference {r["reference"]}: "{r["line"]}"' for r in reading.references]
    lines += [f'Amount {_money(a)}: "{a["line"]}"' for a in reading.amounts]
    if reading.deadline:
        lines.append(f'Deadline {reading.deadline["date"]}: "{reading.deadline["line"]}"')
    if len("\n".join(lines)) <= EVIDENCE_LIMIT:
        return "\n".join(lines)
    kept: list[str] = []
    for line in lines:  # PRD-Q09: whole quoted lines only, and the ones that do not fit are counted
        if len("\n".join([*kept, line])) > EVIDENCE_LIMIT - EVIDENCE_NOTE_ROOM:
            break
        kept.append(line)
    left = len(lines) - len(kept)
    return "\n".join([*kept, f"{left} more quoted lines did not fit in this record; keep the original letter."])


def _proposal(reading: Reading, issuer: str, letter: str, nonce: str) -> str:
    fields = admin_proposal(reading, issuer)["fields"]
    ambiguous = [d["text"] for d in reading.dates if d["ambiguous"]]
    settle = (
        field_error("deadline-error", f"Check the ambiguous date(s) {', '.join(ambiguous)} and enter the deadline yourself if one applies.")
        if ambiguous
        else ""
    )
    deadline_attrs = field_error_attributes("deadline-error") if ambiguous else ""
    notes = "".join(
        f"<p>{_e(label)}:<br><span style='white-space: pre-wrap'>{_e(value)}</span></p>"
        for label, value in (("Letter notes", fields["letter_notes"]), ("Evidence notes", _evidence(reading)))
        if value
    )
    return (
        "<form method='post' action='/letters/confirm' class='card'><h2>Proposed record (not saved yet)</h2>"
        + _hidden({"letter": letter, "nonce": nonce})
        + f"<p><label>Issuer<br><input name='issuer' maxlength='{ISSUER_LIMIT}' required value='{_e(fields['issuer'])}'></label></p>"
        + f"<p><label>Reference<br><input name='reference' maxlength='{REFERENCE_LIMIT}' value='{_e(fields.get('reference', ''))}'></label></p>"
        + f"<p><label>Deadline<br><input type='date' name='due_on' value='{_e(fields.get('due_on', ''))}'{deadline_attrs}></label></p>"
        + settle
        + notes
        + "<p><button class='btn' type='submit'>Confirm and save on this computer</button></p></form>"
    )


def _renewal_form(record_id: str) -> str:
    return (
        "<form method='post' action='/letters/renewal' class='card'><h2>Renewal</h2><p>If this is renewed regularly, work out the next date.</p>"
        + _hidden({"record_id": record_id})
        + "<p><label>Last renewed on<br><input type='date' name='last_on' required></label></p>"
        "<p><label>Every how many months<br><input type='number' name='every_months' min='1' max='120' required></label></p>"
        "<p><button class='btn' type='submit'>Work out the next renewal</button></p></form>"
    )


def _record_view(record: dict[str, Any], renewal: str = "") -> str:
    """The saved record, the renewal, and a draft filled only from this record, each value naming it as its source."""
    fields = record.get("fields") or {}
    record_id = str(record.get("record_id", ""))
    shown = "".join(f"<li>{_e(label)}: {_e(fields.get(name) or 'not set')}</li>" for name, label in FIELD_NAMES.items())
    draft = form_draft(DRAFT_FIELDS, [record])
    filled = "".join(
        f"<li>{_e(FIELD_NAMES[k])}: {_e(v['value'])} <span class='muted'>(from record {_e(v['from'])})</span></li>" for k, v in draft["filled"].items()
    )
    missing = ", ".join(FIELD_NAMES[name] for name in draft["missing"])
    evidence = str(fields.get("evidence_notes") or "")
    notes = str(fields.get("letter_notes") or "")
    scheduled = (
        f"<li>Next renewal: {_e(fields['renewal_on'])} (every {_e(fields.get('renewal_every_months'))} months, "
        f"last renewed {_e(fields.get('renewal_from'))})</li>"
        if fields.get("renewal_on")
        else "<li>Next renewal: not scheduled</li>"
    )
    return (
        f"<section class='card'><h2>Saved record</h2><ul>{shown}{scheduled}</ul>"
        + (f"<p>What it asks of you: <q>{_e(notes)}</q></p>" if notes else "")
        + "<p class='muted'>You can undo a save on the <a href='/actions'>Actions</a> page.</p></section>"
        + renewal
        + _renewal_form(record_id)
        + "<section class='card'><h2>Evidence draft</h2><p><strong>Draft only. Nothing has been sent or submitted.</strong></p>"
        + f"<ul>{filled}</ul>"
        + (f"<p role='alert'>Missing: {_e(missing)}.</p>" if missing else "")
        + (f"<p style='white-space: pre-wrap'>{_e(evidence)}</p>" if evidence else "<p>No quoted evidence was stored.</p>")
        + "</section>"
    )


def _problem(connected: bool, notice: str) -> bytes:
    warning = "" if connected else "<p role='alert'>The Core is not connected: a letter can be read, but no record can be saved.</p>"
    return _document(warning + _letter_form(), notice)


def _read(form: dict[str, str], connected: bool) -> bytes:
    issuer, letter = form.get("issuer", "").strip(), form.get("letter", "")
    if not issuer:
        return _problem(connected, "Say who sent the letter.")
    if len(issuer) > ISSUER_LIMIT:
        return _problem(connected, f"The sender's name is longer than {ISSUER_LIMIT} characters. Shorten it and read the letter again.")
    try:
        reading = read_letter(letter)
    except CoreError:
        return _problem(connected, f"Paste the letter's text, at most {MAX_LETTER_CHARS} characters.")
    proposal = _proposal(reading, issuer, letter, uuid.uuid4().hex) if connected else "<p role='alert'>The Core is not connected: nothing can be saved.</p>"
    return _document(_explanation(reading) + proposal + _letter_form(issuer, letter))


def _confirm(form: dict[str, str], link: Any, today: date) -> bytes:
    issuer, nonce = form.get("issuer", "").strip(), form.get("nonce", "")
    if len(issuer) > ISSUER_LIMIT or len(form.get("reference", "").strip()) > REFERENCE_LIMIT:
        return _problem(True, f"Nothing was saved: the sender is limited to {ISSUER_LIMIT} characters and the reference to {REFERENCE_LIMIT}.")
    try:
        reading = read_letter(form.get("letter", ""))
    except CoreError:
        return _problem(True, "Nothing was saved. Read the letter again.")
    if not issuer or not NONCE.fullmatch(nonce):
        return _problem(True, "Nothing was saved. Read the letter again.")
    fields = admin_proposal(reading, issuer)["fields"]
    # The owner's own entries replace the proposed reference and deadline; an emptied field is left out.
    for name, value in (("reference", form.get("reference", "").strip()), ("due_on", form.get("due_on", "").strip())):
        if value:
            fields[name] = value
        else:
            fields.pop(name, None)
    if evidence := _evidence(reading):
        fields["evidence_notes"] = evidence
    record_id = f"letter-{nonce[:24]}"
    payload = {"id": record_id, "date": today.isoformat(), "title": f"Letter from {fields['issuer']}"[:160], "fields": fields}
    outcome = link.admin_create(payload, f"letter-confirm-{nonce}")
    record = _saved_record(link, record_id) if outcome is not None and outcome.get("status") == "done" else None
    if record is None:
        return _problem(True, "The record was not confirmed as saved. Check the deadline is a real date and that Atlas is connected.")
    return _document(_record_view(record), "Record saved on this computer. Nothing was sent.")


def _next_date(form: dict[str, str], today: date) -> dict[str, Any] | None:
    months = form.get("every_months", "")
    try:
        return next_renewal(form.get("last_on", ""), int(months) if months.isdecimal() and len(months) <= 3 else 0, today.isoformat())  # noqa: PLR2004
    except CoreError:
        return None


NO_DATE = "No renewal date: give a past date and a whole number of months from 1 to 120."


def _renewal(form: dict[str, str], link: Any, today: date) -> bytes:
    """Work out the next renewal and offer to save it. Nothing is written here."""
    record = _saved_record(link, form.get("record_id", ""))
    if record is None:
        return _problem(True, "That record could not be read.")
    found = _next_date(form, today)
    if found is None:
        return _document(_record_view(record), NO_DATE)
    clamped = " The day was moved to the last day of a shorter month." if found["clamped"] else ""
    values = {
        "record_id": record["record_id"],
        "version": str(record.get("version", "")),
        "nonce": uuid.uuid4().hex,
        "last_on": form["last_on"],
        "every_months": str(int(form["every_months"])),
        "next_on": found["due_on"],
    }
    shown = (
        f"<section class='card' role='status'><h2>Next renewal: {_e(found['due_on'])}</h2><p>{_e(found['days_left'])} days left from {_e(today.isoformat())}. "
        f"Renewal dates passed since the last one: {_e(found['missed'])}.{clamped} This date is not saved yet.</p>"
        f"<form method='post' action='/letters/renewal/save'>{_hidden(values)}<p><button class='btn' type='submit'>Save this renewal schedule</button></p></form></section>"
    )
    return _document(_record_view(record, shown))


def _save_renewal(form: dict[str, str], link: Any, today: date) -> bytes:
    """The owner's confirmed schedule, written onto the saved record with `admin.edit`, only if the date shown is still the right one."""
    record_id, version, nonce = (form.get(name, "") for name in ("record_id", "version", "nonce"))
    record = _saved_record(link, record_id)
    if record is None:
        return _problem(True, "That record could not be read.")
    found = _next_date(form, today)
    if found is None or found["due_on"] != form.get("next_on") or not NONCE.fullmatch(nonce) or not re.fullmatch(r"[0-9]{1,9}", version):
        return _document(_record_view(record), "Nothing was saved. Work out the renewal again.")
    fields = {"renewal_from": form["last_on"], "renewal_every_months": str(int(form["every_months"])), "renewal_on": found["due_on"]}
    outcome = link.admin_edit({"id": record_id, "expected_version": int(version), "fields": fields}, f"letter-renew-{nonce}")
    record = _saved_record(link, record_id) or record
    if outcome is None or outcome.get("status") != "done":
        return _document(_record_view(record), "Nothing was saved: the record changed or Atlas did not take it. Work out the renewal again.")
    return _document(_record_view(record), "Renewal schedule saved on this computer. Nothing was sent.")


def handle(path: str, form: dict[str, str], link: Any, today: date) -> bytes:
    """One posted form. Reading works without the Core; saving and the saved record need it."""
    if path == "/letters/read":
        return _read(form, link is not None)
    if link is None:
        return page(None, notice="Nothing was saved.")
    steps = {"/letters/confirm": _confirm, "/letters/renewal": _renewal, "/letters/renewal/save": _save_renewal}
    return steps[path](form, link, today)
