"""UC-066: the household page (`/household`): rooms and their items, papers and care dates, one shopping list, and project quotes.

Items and the owner's own grocery items are Core records, changed only by the reversible local actions in `HOUSEHOLD_ACTIONS` with a
receipt and an undo. Projects, quotes and the meal plan's shopping lines come from the Core's household workspaces. Nothing here buys,
books, contacts anyone, or deletes an original document.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from html import escape
from typing import Any
from urllib.parse import quote

import atlas_household_evidence_web as evidence_web
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS
from atlas_week_web import PAGE_CSS as WEEK_CSS
from atlas_week_web import WEEK_API, shopping_rows

from atlas_core.exact import ExactError, add_months, days_between

ROUTE = "/household"
PROJECTS_API = "/v1/household/projects"
MAX_FORM = 24 * 1024
MAX_PAGES = 40
SOON_DAYS = 60
UNPLACED = "No room yet"
CARE = (("return_by", "Return by"), ("warranty_until", "Warranty ends"), ("maintenance_due", "Maintenance due"), ("repair_due", "Repair due"))
STAGES = {"idea": "Idea", "collecting_quotes": "Collecting quotes", "chosen": "Quote chosen", "under_way": "Under way", "done": "Done"}
STANCE = {"included": "Included", "excluded": "Not included", "not_stated": "Not stated"}
PART_NAMES = ("labour_minor", "materials_minor", "other_minor")
MONEY = {"total_minor": "Total stated", "labour_minor": "Labour", "materials_minor": "Materials", "other_minor": "Other costs", "tax_minor": "Tax"}
POSTS = frozenset(
    f"{ROUTE}/{name}"
    for name in (
        "item",
        "move",
        "move-review",
        "papers",
        "maintained",
        "undo",
        "grocery",
        "grocery-done",
        "bought",
        "project",
        "stage",
        "quote",
        "choose",
        "remove-quote",
        "quote-review",
        "quote-source",
        "quote-save",
        "quote-model",
        "assist-review",
        "assist-model",
    )
)
_NONCE = re.compile(r"[0-9a-f]{24}")
_RECORD = re.compile(r"[A-Za-z0-9._-]{1,120}")
_AMOUNT = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,2})?")
PAGE_CSS = (
    WEEK_CSS
    + """
.rooms{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,290px),1fr));gap:14px;margin:12px 0}
.room{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:14px 16px}
.room>h3{margin:0 0 4px}
.room details{border-top:1px solid var(--line);padding:8px 0}
.room summary{cursor:pointer;font-weight:650}
.room form{margin:10px 0}
.room dl{margin:8px 0;display:grid;grid-template-columns:auto 1fr;gap:4px 12px}
.room dt{color:var(--muted)}
.room dd{margin:0}
"""
)


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _form(name: str, inner: str, **hidden: object) -> str:
    fields = "".join(f"<input type='hidden' name='{k}' value='{_e(v)}'>" for k, v in {"nonce": secrets.token_hex(12), **hidden}.items())
    return f"<form method='post' action='{ROUTE}/{name}'>{fields}{inner}</form>"


def _box(name: str, label: str, size: int = 120, value: object = "", extra: str = "") -> str:
    return f"<label>{_e(label)} <input name='{name}' maxlength='{size}' value='{_e(value)}'{extra}></label>"


def _day_box(name: str, label: str, value: object = "", extra: str = "") -> str:
    return f"<label>{_e(label)} <input type='date' name='{name}' value='{_e(value)}'{extra}></label>"


def records(link: Any, domain: str) -> tuple[list[dict[str, Any]] | None, bool]:
    """Every record of the domain, page by page, and whether that is all of them. None when the Core did not answer."""
    rows: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(MAX_PAGES):
        listed = link.fetch(f"/v1/records/{domain}" + (f"?cursor={cursor}" if cursor else ""))
        if listed is None:
            return (rows, False) if rows else (None, False)
        rows += listed["records"]
        cursor = listed.get("next_cursor") or ""
        if not cursor:
            return rows, True
    return rows, False


def _paper(name: str, files: list[str]) -> str:
    """A receipt or manual: a link when it is in the documents folder, else the name with the fact that it is not there."""
    if not name:
        return "Not recorded"
    return f"<a href='/documents?f={quote(name)}'>{_e(name)}</a>" if name in files else f"{_e(name)} <small>(not in your documents folder)</small>"


def _when(day: str, today: date) -> str:
    try:
        left = days_between(today.isoformat(), day)
    except ExactError:
        return day
    return f"{day} ({f'in {left} days' if left > 1 else 'tomorrow' if left == 1 else 'today' if left == 0 else f'{-left} days ago'})"


def _item(row: dict[str, Any], rooms: list[str], files: list[str], today: date, opened: str) -> str:
    data, same = row["fields"], {"id": row["id"], "version": row["version"]}
    every = data.get("maintenance_every_months")
    facts = [
        ("Receipt", _paper(data.get("receipt_ref", ""), files)),
        ("Manual", _paper(data.get("manual_ref", ""), files)),
        ("Warranty", _e(_when(data["warranty_until"], today)) if data.get("warranty_until") else "Not recorded"),
        (
            "Maintenance",
            (_e(_when(data["maintenance_due"], today)) if data.get("maintenance_due") else "Not recorded") + (f", every {_e(every)} months" if every else ""),
        ),
    ]
    if data.get("maintenance_last"):
        facts.append(("Last done", _e(data["maintenance_last"])))
    here = data.get("location", "")
    places = "".join(f"<option value='{_e(r)}'></option>" for r in rooms if r != here)
    listing = f"rooms-{_e(row['id'])}"
    review_move = f"<label>Move to <input name='room' maxlength='60' required list='{listing}'></label><datalist id='{listing}'>{places}</datalist><button type='submit'>Review move</button>"
    papers = (
        _box("receipt_ref", "Receipt document", 200, data.get("receipt_ref", ""), " list='home-files'")
        + _box("manual_ref", "Manual document", 200, data.get("manual_ref", ""), " list='home-files'")
        + _day_box("warranty_until", "Warranty ends", data.get("warranty_until", ""))
        + _day_box("maintenance_due", "Maintenance due", data.get("maintenance_due", ""))
        + _box("maintenance_every_months", "Repeat every, months", 3, every or "", " inputmode='numeric'")
        + "<button type='submit'>Save</button>"
    )
    done = _day_box("on", "Maintenance done on", today.isoformat(), " required") + "<button type='submit'>Record it</button>"
    return (
        f"<details id='item-{_e(row['id'])}'{' open' if opened == row['id'] else ''}><summary>{_e(row['title'])}</summary>"
        f"<dl>{''.join(f'<dt>{name}</dt><dd>{value}</dd>' for name, value in facts)}</dl>"
        f"{_form('move-review', review_move, **same)}{_form('maintained', done, **same)}<details><summary>Papers and dates</summary>{_form('papers', papers, **same)}</details></details>"
    )


def _owned(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r["fields"].get("ownership_status") not in ("returned", "sold")]


def _rooms(rows: list[dict[str, Any]] | None, whole: bool, files: list[str], today: date, opened: str) -> str:
    head = "<h2 id='rooms'>Rooms</h2>"
    if rows is None:
        return head + "<p role='alert'>The Core did not return your items, so none are shown.</p>"
    held = _owned(rows)
    places: dict[str, list[dict[str, Any]]] = {}
    for row in sorted(held, key=lambda r: r["title"].casefold()):
        places.setdefault(row["fields"].get("location") or UNPLACED, []).append(row)
    names = sorted((p for p in places if p != UNPLACED), key=str.casefold)
    cards = "".join(
        f"<section class='room' aria-label='{_e(name)}'><h3>{_e(name)} <small>{len(places[name])}</small></h3>"
        f"{''.join(_item(row, names, files, today, opened) for row in places[name])}</section>"
        for name in (*names, *([UNPLACED] if UNPLACED in places else []))
    )
    add = (
        _box("title", "Item", 120, extra=" required")
        + "<label>Room <input name='room' maxlength='60' required list='all-rooms'></label>"
        + _day_box("bought_on", "Bought on", extra=" required")
        + _box("receipt_ref", "Receipt document", 200, extra=" list='home-files'")
        + _box("manual_ref", "Manual document", 200, extra=" list='home-files'")
        + _day_box("warranty_until", "Warranty ends")
        + _day_box("maintenance_due", "Maintenance due")
        + _box("maintenance_every_months", "Repeat every, months", 3, extra=" inputmode='numeric'")
        + "<button type='submit'>Add item</button>"
    )
    lists = (
        "<datalist id='all-rooms'>" + "".join(f"<option value='{_e(n)}'></option>" for n in names) + "</datalist>"
        "<datalist id='home-files'>" + "".join(f"<option value='{_e(n)}'></option>" for n in files) + "</datalist>"
    )
    partial = "" if whole else "<p role='status'>Not every item could be read, so this list is incomplete.</p>"
    empty = "" if cards else "<p>No items yet. Add the first one below.</p>"
    return f"{head}{partial}{empty}<div class='rooms'>{cards}</div><details class='card'{'' if cards else ' open'}><summary>Add an item</summary>{_form('item', add)}</details>{lists}"


def _care(rows: list[dict[str, Any]] | None, today: date) -> str:
    """Care dates in the next 60 days and anything overdue, soonest first. Dates recorded further ahead stay on the item."""
    if rows is None:
        return "<section class='card'><h2>Needs attention</h2><p role='alert'>Inventory records are unavailable; care dates cannot be checked.</p></section>"
    found = []
    for row in _owned(rows):
        for field, words in CARE:
            day = row["fields"].get(field)
            if not day or (field == "repair_due" and row["fields"].get("repair_status") == "finished"):
                continue
            left = days_between(today.isoformat(), day)
            if left <= SOON_DAYS and (left >= 0 or field in ("maintenance_due", "repair_due")):
                found.append((day, words, row))
    listed = "".join(
        f"<li><strong>{_e(_when(day, today))}</strong> {words}: <a href='#item-{_e(row['id'])}'>{_e(row['title'])}</a></li>"
        for day, words, row in sorted(found, key=lambda f: (f[0], f[1], f[2]["title"]))
    )
    body = f"<ol class='timeline'>{listed}</ol>" if listed else f"<p>No recorded date falls in the next {SOON_DAYS} days.</p>"
    return f"<section class='card'><h2>Needs attention</h2>{body}</section>"


def _shopping(plan: dict[str, Any] | None, own: list[dict[str, Any]] | None) -> str:
    meals = "<p role='alert'>The Core did not return the meal plan's list.</p>" if plan is None else shopping_rows(plan, ROUTE + "/bought")
    rows = "".join(
        f"<li{' class=got' if row['fields'].get('status') == 'bought' else ''}><span><b>{_e(row['title'])}</b>{': ' + _e(row['fields']['quantity']) if row['fields'].get('quantity') else ''}</span>"
        + _form(
            "grocery-done",
            f"<button type='submit'>{'Not bought' if row['fields'].get('status') == 'bought' else 'Got it'}</button>",
            id=row["id"],
            version=row["version"],
            status="needed" if row["fields"].get("status") == "bought" else "bought",
        )
        + "</li>"
        for row in sorted(own or [], key=lambda r: (r["fields"].get("status") == "bought", r["title"].casefold()))
    )
    mine = (
        f"<ul class='grocery'>{rows}</ul>"
        if rows
        else "<p>Nothing added by you.</p>"
        if own is not None
        else "<p role='alert'>The Core did not return your own items.</p>"
    )
    add = _box("title", "Item", 120, extra=" required") + _box("quantity", "How much", 40) + "<button type='submit'>Add</button>"
    week = f" for the week of {_e(plan['week_start'])}" if plan and plan["week_start"] else ""
    return (
        f"<section class='card wide' id='shopping'><h2>Shopping list</h2><h3>From your meal plan{week}</h3>{meals}"
        f"<p><a href='/week'>Change the meals</a></p><h3>Your own items</h3>{mine}{_form('grocery', add)}<p><small>Atlas orders nothing.</small></p></section>"
    )


def _money(minor: int | None, currency: str) -> str:
    return "Unknown" if minor is None else f"{currency} {minor // 100}.{minor % 100:02d}"


def _known(value: object, unit: str = "") -> str:
    return "Unknown" if value is None else f"{value}{unit}"


def _comparison(project: dict[str, Any]) -> str:
    quotes, result = project["quotes"], project["comparison"]
    head = "".join(f"<th scope='col'>{_e(q['supplier'])}</th>" for q in quotes)

    def row(words: str, cells: list[str]) -> str:
        return f"<tr><th scope='row'>{_e(words)}</th>{''.join(f'<td>{c}</td>' for c in cells)}</tr>"

    taxed = {True: "Yes", False: "No", None: "Unknown"}
    rows = [
        row("Total with tax", [f"<strong>{_e(_money(q['comparable_total_minor'], q['currency']))}</strong>" for q in quotes]),
        *(row(words, [_e(_money(q[name], q["currency"])) for q in quotes]) for name, words in MONEY.items()),
        row("Tax in the stated total", [taxed[q["tax_included"]] for q in quotes]),
        row("Can start", [_e(_known(q["start_on"])) for q in quotes]),
        row("Duration", [_e(_known(q["duration_days"], " days")) for q in quotes]),
        row("Warranty", [_e(_known(q["warranty_months"], " months")) for q in quotes]),
        row("Valid until", [_e(_known(q["valid_until"])) for q in quotes]),
    ]
    if result:
        rows += [row(s["item"], [STANCE[c["stance"]] for c in s["quotes"]]) for s in result["scope"]]
    rows.append(
        row(
            "Source",
            [
                f"{_e(q['source'])}<br><small>{'dated ' + _e(q['source_date']) if q['source_date'] else 'date unknown'}</small>"
                + (
                    _form("quote-source", "<button type='submit'>Open exact original</button>", project_id=project["id"], quote_id=q["id"])
                    if q.get("evidence")
                    else "<p class='note'>Owner-entered figures; exact original not verified.</p>"
                )
                for q in quotes
            ],
        )
    )
    rows.append(row("Figures add up", [{True: "Yes", False: "No, unresolved", None: "Cannot be checked"}[q["adds_up"]] for q in quotes]))
    actions = [
        ("<strong>Your choice</strong>" + _form("choose", "<button type='submit'>Undo choice</button>", project_id=project["id"], revision=project["revision"]))
        if project["chosen"] == q["id"]
        else _form("choose", "<button type='submit'>Choose</button>", project_id=project["id"], quote_id=q["id"], revision=project["revision"])
        + _form("remove-quote", "<button type='submit'>Remove</button>", project_id=project["id"], quote_id=q["id"], revision=project["revision"])
        for q in quotes
    ]
    provenance = (
        "<p class='note'>Comparison uses saved reviewed figures. Open exact original to check whether it is unchanged.</p>"
        if any(q.get("evidence") for q in quotes)
        else ""
    )
    return f"{_verdict(quotes, result)}{provenance}<table><thead><tr><th scope='col'>Compare</th>{head}</tr></thead><tbody>{''.join(rows)}{row('Decision', actions)}</tbody></table>"


def _verdict(quotes: list[dict[str, Any]], result: dict[str, Any] | None) -> str:
    if result is None:
        return "<p>Add a second quote to compare.</p>"
    names = {q["id"]: q["supplier"] for q in quotes}
    conflicting = [q for q in quotes if q["adds_up"] is False]
    if conflicting:  # no winner while any quote's own figures disagree: the figures are shown as written, and nothing is ranked
        stated = "".join(
            f"<li>{_e(q['supplier'])} (source {_e(q['source'])}): stated total {_e(_money(q['total_minor'], q['currency']))}, "
            f"parts {_e(_money(sum(q[name] for name in PART_NAMES), q['currency']))}, tax {_e(_money(q['tax_minor'], q['currency']))}</li>"
            for q in conflicting
        )
        return (
            "<p role='status'>No quote is called cheaper: the figures do not add up, so the total is unresolved for "
            f"{_e(', '.join(q['supplier'] for q in conflicting))}. The figures as written:</p><ul>{stated}</ul>"
        )
    if result["not_ranked"] == "different_currencies":
        return "<p role='status'>These quotes are in different currencies. Atlas does not convert them, so none is called cheaper.</p>"
    if result["not_ranked"]:
        missing = ", ".join(names[i] for i in result["not_established"])
        return f"<p role='status'>No quote is called cheaper: the total with tax is not established for {_e(missing)}. Ask what is marked unknown.</p>"
    gap = _money(result["difference_minor"], quotes[0]["currency"])
    said = f"{_e(names[result['lowest']])} has the lowest total with tax, by {_e(gap)}." if result["lowest"] else "The lowest totals with tax are the same."
    return f"<p role='status'><strong>{said}</strong>{'' if result['same_scope'] else ' The quotes do not state the same work, so compare the rows below too.'}</p>"


def _quote_form(project: dict[str, Any]) -> str:
    money = "".join(_box(name, words, 12, extra=" inputmode='decimal'") for name, words in MONEY.items())
    inner = (
        _box("supplier", "Supplier", 120, extra=" required")
        + _box("source", "Where the quote is from", 200, extra=" required list='home-files'")
        + _day_box("source_date", "Quote date")
        + _box("currency", "Currency", 3, "EUR", " required")
        + money
        + "<label>Tax in the stated total <select name='tax_included'><option value=''>Unknown</option><option value='1'>Yes</option><option value='0'>No</option></select></label>"
        + _day_box("start_on", "Can start")
        + _box("duration_days", "Duration, days", 4, extra=" inputmode='numeric'")
        + _box("warranty_months", "Warranty, months", 3, extra=" inputmode='numeric'")
        + _day_box("valid_until", "Valid until")
        + "<label>Work included, one a line <textarea name='includes' maxlength='3000'></textarea></label>"
        + "<label>Work not included, one a line <textarea name='excludes' maxlength='3000'></textarea></label><button type='submit'>Add quote</button>"
    )
    return (
        "<details><summary>Add a quote</summary><p><small>Copy the figures from the quote. Leave blank what it does not say; it stays unknown.</small></p>"
        + _form("quote", inner, project_id=project["id"], revision=project["revision"])
        + "</details>"
    )


def _projects(state: dict[str, Any] | None) -> str:
    head = "<h2 id='projects'>Projects and quotes</h2>"
    if state is None:
        return head + "<p role='alert'>The Core did not return your projects.</p>"
    cards = []
    for raw in state["projects"]:
        project = {**raw, "revision": state["revision"]}
        options = "".join(f"<option value='{k}'{' selected' if k == raw['stage'] else ''}>{v}</option>" for k, v in STAGES.items())
        stage = _form(
            "stage",
            f"<label>Stage <select name='stage'>{options}</select></label><button type='submit'>Save stage</button>",
            project_id=raw["id"],
            revision=state["revision"],
        )
        table = _comparison(project) if raw["quotes"] else "<p>No quotes yet.</p>"
        cards.append(
            f"<section class='card' id='{_e(raw['id'])}'><h3>{_e(raw['title'])}</h3>{stage}{table}{evidence_web.source_picker(project)}{_quote_form(project)}</section>"
        )
    add = _form("project", _box("title", "New project", 120, extra=" required") + "<button type='submit'>Add project</button>", revision=state["revision"])
    note = "<p><small>Choosing a quote only records your decision here. Atlas does not contact, book or pay anyone.</small></p>"
    return head + (note if cards else "<p>No projects yet.</p>") + "".join(cards) + add


def _html(body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Household</title><style>{CSS}{PAGE_CSS}</style></head><body>{open_shell('house')}<h1>Household</h1>{body}{close_shell()}</body></html>"
    ).encode()


def page(link: Any, files: list[str], today: date, notice: str = "", opened: str = "", receipt: str = "", reviewed_panel: str = "") -> bytes:
    """Render the household page with its inventory and an optional notice."""
    if link is None:
        return _html(empty_state("The Core is not connected", "Start Atlas with the Core connection to use this.", "/home", "Back to home"))
    rows, whole = records(link, "inventory")
    own, _ = records(link, "groceries")
    undo = _form("undo", "<button type='submit'>Undo</button>", action_id=receipt) if re.fullmatch(r"[0-9a-f]{16}", receipt) else ""
    said = f"<div role='status'><p><strong>{_e(notice)}</strong></p>{undo}</div>" if notice else ""
    jump = "<p class='pill-row'><a href='#rooms'>Rooms</a><a href='#shopping'>Shopping</a><a href='#projects'>Projects</a><a href='/pages/energy'>Energy and heating</a></p>"
    plan = link.household(WEEK_API, None).get("result")
    top = f"<div class='panels'>{_care(rows, today)}{_shopping(plan, own)}</div>"
    assist = (
        "<details class='card'><summary>Local model help · review records first</summary>"
        + _form(
            "assist-review",
            "<label>Help with <select name='kind'><option value='rooms'>Grouping items</option><option value='shopping'>Shopping</option>"
            "<option value='care'>Maintenance and care</option></select></label><button type='submit'>Review selected facts</button>",
        )
        + "</details>"
    )
    return _html(
        said + jump + reviewed_panel + assist + _rooms(rows, whole, files, today, opened) + top + _projects(link.household(PROJECTS_API, None).get("result"))
    )


# ---- changes --------------------------------------------------------------------------------------------------------------------------------
NOT_SAVED = "Nothing was changed. Check the form and try again."
STALE = "Nothing was changed: this page was out of date. The current state is shown."


def _clean(form: dict[str, str], name: str) -> str:
    return " ".join(form.get(name, "").split())


def _papers(form: dict[str, str]) -> dict[str, str]:
    return {k: _clean(form, k) for k in ("receipt_ref", "manual_ref", "warranty_until", "maintenance_due", "maintenance_every_months")}


def _record_change(name: str, form: dict[str, str], link: Any, today: date) -> tuple[str, dict[str, Any], str]:
    """(gateway action, payload, what to say when done). Raises ValueError for a form that cannot be right."""
    nonce, record = form.get("nonce", ""), form.get("id", "")
    if name in ("item", "grocery"):
        title = _clean(form, "title")
        if not title:
            raise ValueError("title")
        if name == "item":
            fields = {k: v for k, v in _papers(form).items() if v} | {"location": _clean(form, "room"), "ownership_status": "owned"}
            made = {"id": f"item-{nonce}", "date": date.fromisoformat(form.get("bought_on", "")).isoformat(), "title": title, "fields": fields}
            return "inventory.create", made, f"Added {title}."
        fields = {"status": "needed"} | ({"quantity": _clean(form, "quantity")} if _clean(form, "quantity") else {})
        return "groceries.create", {"id": f"grocery-{nonce}", "date": today.isoformat(), "title": title, "fields": fields}, f"Added {title}."
    if not _RECORD.fullmatch(record) or not re.fullmatch(r"[1-9][0-9]{0,8}", form.get("version", "")):
        raise ValueError("record")
    edit: dict[str, Any] = {"id": record, "expected_version": int(form["version"])}
    if name == "grocery-done":
        return "groceries.edit", {**edit, "fields": {"status": form.get("status", "")}}, "Shopping list updated."
    if name == "move":
        if form.get("confirmed") != "yes" or not _clean(form, "room"):
            raise ValueError("confirm")  # only the reviewed confirmation form sends this; a bare move saves nothing
        return "inventory.edit", {**edit, "fields": {"location": _clean(form, "room")}}, f"Moved to {_clean(form, 'room')}."
    if name == "papers":
        return "inventory.edit", {**edit, "fields": _papers(form)}, "Papers and dates saved."
    done = date.fromisoformat(form.get("on", "")).isoformat()
    rows, _ = records(link, "inventory")
    held = next((r["fields"] for r in rows or [] if r["id"] == record), None)
    if held is None:
        raise ValueError("record")
    every = held.get("maintenance_every_months")
    due = add_months(done, int(every))[0] if every else ""
    said = f"Maintenance recorded. Next due {due}." if due else "Maintenance recorded. No repeat is set, so there is no next date."
    return "inventory.edit", {**edit, "fields": {"maintenance_last": done, "maintenance_due": due}}, said


def _minor(form: dict[str, str], name: str) -> int | None:
    raw = form.get(name, "").strip()
    if not raw:
        return None
    if not _AMOUNT.fullmatch(raw):
        raise ValueError(name)
    return int(Decimal(raw) * 100)


def _whole(form: dict[str, str], name: str) -> int | None:
    raw = form.get(name, "").strip()
    if raw and not re.fullmatch(r"[0-9]{1,4}", raw):
        raise ValueError(name)
    return int(raw) if raw else None


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _project_change(name: str, form: dict[str, str]) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]{1,9}", form.get("revision", "")):
        raise ValueError("revision")
    body: dict[str, Any] = {"op": name.replace("-", "_"), "revision": int(form["revision"])}
    if name == "project":
        return {**body, "title": _clean(form, "title")}
    body["project_id"] = form.get("project_id", "")
    if name == "stage":
        return {**body, "stage": form.get("stage", "")}
    if name in ("choose", "remove-quote"):
        return {**body, "quote_id": form.get("quote_id") or None}
    return {
        **body,
        "supplier": _clean(form, "supplier"),
        "source": _clean(form, "source"),
        "currency": _clean(form, "currency").upper(),
        **{field: form.get(field, "").strip() or None for field in ("source_date", "start_on", "valid_until")},
        **{field: _minor(form, field) for field in MONEY},
        "tax_included": {"1": True, "0": False}.get(form.get("tax_included", "")),
        "duration_days": _whole(form, "duration_days"),
        "warranty_months": _whole(form, "warranty_months"),
        "includes": _lines(form.get("includes", "")),
        "excludes": _lines(form.get("excludes", "")),
    }


def _workspace(name: str, form: dict[str, str], link: Any, _today: date) -> tuple[str, str]:
    if name == "bought":
        body = {
            "op": "bought",
            "revision": int(form.get("revision", "")),
            "food": form.get("food", ""),
            "unit": form.get("unit", ""),
            "bought": form.get("bought") == "1",
        }
        reply = link.household(WEEK_API, body)
    else:
        reply = link.household(PROJECTS_API, _project_change(name, form))
    if "result" in reply:
        return "Saved.", ""
    return (STALE if reply.get("code") == "conflict" else NOT_SAVED), ""


def _act(name: str, form: dict[str, str], link: Any, today: date) -> tuple[str, str]:
    if name == "undo":
        reply = link.undo(form.get("action_id", ""))
        return ("Undone." if reply is not None and reply.get("status") == "done" else "Not undone: it was changed again since, or already undone."), ""
    if not _NONCE.fullmatch(form.get("nonce", "")):
        raise ValueError("nonce")
    action, payload, said = _record_change(name, form, link, today)
    reply = link.household_act(action, payload, f"household-{form['nonce']}")
    if reply is None or reply.get("status") != "done":
        return (STALE if reply is not None and reply.get("code") == "conflict" else NOT_SAVED), ""
    return said, str(reply.get("action_id") or "")


def _move_review(form: dict[str, str], link: Any) -> str | None:
    """UC-066 room decision: the owner sees the exact move and confirms it before anything is saved. None when the form cannot be right."""
    record, room = form.get("id", ""), _clean(form, "room")
    if not _RECORD.fullmatch(record) or not room or not re.fullmatch(r"[1-9][0-9]{0,8}", form.get("version", "")):
        return None
    rows, _ = records(link, "inventory")
    row = next((r for r in rows or [] if r["id"] == record and str(r["version"]) == form["version"]), None)
    if row is None:
        return None
    here = row["fields"].get("location") or UNPLACED
    if room == here:
        return "<section class='card' role='status'><p>That item is already in " + _e(room) + ". Nothing was changed.</p></section>"
    confirm = _form("move", "<button type='submit'>Confirm move</button>", id=record, version=form["version"], room=room, confirmed="yes")
    return (
        f"<section class='card' aria-label='Review move'><h3>Review move</h3>"
        f"<p>{_e(row['title'])}: from <strong>{_e(here)}</strong> to <strong>{_e(room)}</strong>.</p>"
        f"<p>Nothing is changed until you confirm.</p>{confirm}</section>"
    )


def handle(path: str, form: dict[str, str], link: Any, files: list[str], today: date, read: Callable[[str], Any] | None = None) -> bytes:
    """Route a household POST request to its action and return the rendered page."""
    name = path.removeprefix(ROUTE + "/")
    if link is None:
        return page(None, files, today)
    if name in {"quote-review", "quote-source", "quote-save", "quote-model"}:
        if read is None:
            return page(link, files, today, "The selected original opener is unavailable.")
        panel, notice = evidence_web.selected_quote(name, form, link, read)
        return page(link, files, today, notice, reviewed_panel=panel)
    if name == "move-review":
        review = _move_review(form, link)
        return page(link, files, today, "" if review else NOT_SAVED, reviewed_panel=review or "")
    if name in {"assist-review", "assist-model"}:
        return page(link, files, today, reviewed_panel=evidence_web.assistance(name, form, link, records))
    try:
        run = _workspace if name in ("bought", "project", "stage", "quote", "choose", "remove-quote") else _act
        notice, receipt = run(name, form, link, today)
    except (ValueError, ExactError):
        notice, receipt = NOT_SAVED, ""
    return page(link, files, today, notice, form.get("id", ""), receipt)
