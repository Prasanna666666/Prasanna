"""The goal page (UC-004, UC-030, UC-L10, PRD 4.7): plan a goal over the permitted sources, then review and run two local steps.

It uses the Core's signed, owner-only goal preview and action plan routes. A goal preview only reads. The two steps (one calendar event,
one note) are shown with their exact content and effects first, and run only after the owner confirms. The Core refuses a run whose steps
differ from the previewed ones. Goal words and step content travel in POST bodies, never in the address bar.
"""

from __future__ import annotations

import hashlib
import html
import uuid
from typing import Any

from atlas_calendar_web import DEFAULT_ZONE, _resolve, _zone_name
from atlas_chat_web import _connected
from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

PREVIEW = "/v1/goals/preview"
POST_PATHS = frozenset({"/goal/preview", "/goal/review", "/goal/run"})
MAX_FORM_BYTES = 40_000
GOAL_LIMIT, TITLE_LIMIT, NOTE_LIMIT = 400, 120, 1000
STEP_FIELDS = ("event_id", "note_id", "title", "starts", "ends", "note_title", "note_text")
CHECKS = {
    "checked": "Figures and dates were compared across the sources.",
    "partial": "Only part of the sources could be compared.",
    "not_enough_evidence": "Not enough evidence to compare: it needs matching records from at least two sources.",
    "unavailable": "The comparison could not be made.",
}
EFFECTS = {"local_reversible": "Changes only this computer; it can be undone."}
NAMES = {"calendar.create": "Add a calendar event", "notes.create": "Add a note"}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _hidden(values: dict[str, str]) -> str:
    return "".join(f"<input type='hidden' name='{_e(k)}' value='{_e(v)}'>" for k, v in values.items())


def _goal_form(goal: str = "") -> str:
    return (
        "<form method='post' action='/goal/preview' class='card'><p><label>What do you want to get done?<br>"
        f"<input name='goal' size='60' maxlength='{GOAL_LIMIT}' required value='{_e(goal)}'></label></p>"
        "<p><button class='btn' type='submit'>Plan it</button></p></form>"
    )


def _document(body: str, notice: str = "") -> bytes:
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    head = (
        "<div class='content-head'><h1>Plan a goal</h1><p class='lead'>Atlas reads only the sources you allowed. Nothing runs until you confirm it.</p></div>"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas goal</title><style>" + _CSS + "</style></head><body>" + open_shell("home") + head + alert + body + close_shell() + "</body></html>"
    ).encode()


def page(link: Any, notice: str = "") -> bytes:
    """Render the goal planning page, or an alert when the Core is not connected."""
    if link is None:
        return _document("<p role='alert'>Planning is unavailable: the Core is not connected.</p>")
    return _document(_goal_form(), notice)


def _clarify(goal: str) -> str:
    return (
        "<form method='post' action='/goal/preview' class='card'><h2>One question first</h2><p>Nothing has been read yet.</p>"
        f"{_hidden({'goal': goal})}<p><label>What result do you want from &ldquo;{_e(goal)}&rdquo;?<br>"
        "<input name='outcome' size='60' maxlength='200' required></label></p><p><button class='btn' type='submit'>Plan it</button></p></form>"
    )


def _sources(result: dict[str, Any]) -> str:
    rows = "".join(
        f"<li>{_e(s.get('source_type'))}: {_e(str(s.get('state')).replace('_', ' '))} ({_e(s.get('visible_count'))} shown)</li>"
        for s in result.get("sources") or []
    )
    return f"<section class='card'><h2>Sources</h2><p class='muted'>'denied' means you have not allowed it.</p><ul>{rows}</ul></section>"


def _outcomes(result: dict[str, Any]) -> str:
    checks = result.get("specialist_checks") or {}
    state = result.get("comparison_state")
    compared = f"<p>{_e(CHECKS.get(str(state), state))}</p>" if state else "<p>No comparison was made: it needs at least two sources.</p>"
    return (
        f"<section class='card'><h2>Checked outcomes</h2><p>Result: {_e(str(result.get('status')).replace('_', ' '))}. "
        f"Source readers planned {_e(checks.get('planned'))}, ran {_e(checks.get('ran'))}, output checked {_e(checks.get('checked'))}.</p>{compared}</section>"
    )


def _conflicts(result: dict[str, Any]) -> str:
    cards = []
    for conflict in result.get("conflicts") or []:
        unit = str(conflict.get("currency") or conflict.get("unit") or "")
        about = unit or str(conflict.get("field", "")).replace("_", " ")
        rows = "".join(
            f"<li><strong>{_e((unit + ' ' + str(f.get('exact_value'))).strip())}</strong> from {_e(f.get('source_type'))}, "
            f"{'dated ' + _e(f['dated']) if f.get('dated') else 'no date recorded'} <span class='muted'>({_e(f.get('source_id'))})</span>"
            f"<br><span style='white-space: pre-wrap'>{_e(f.get('excerpt'))}</span></li>"
            for f in conflict.get("figures") or []
        )
        more = f"<p>{_e(conflict['more_figures'])} more different values are not listed.</p>" if conflict.get("more_figures") else ""
        cards.append(
            f"<section class='card' role='status'><h2>Unresolved conflict: {_e(about)}</h2><ul>{rows}</ul>{more}"
            "<p>Why it is unresolved: the sources state different values and Atlas has not established which source to trust. "
            "A later date does not settle it. The values are not averaged, combined or chosen between; confirm which one applies.</p></section>"
        )
    return "".join(cards)


def _tasks(result: dict[str, Any], goal: str) -> str:
    rows = []
    for t in result.get("tasks") or []:
        objective = goal if t.get("objective") == "owner_goal" else t.get("objective")
        terms = (
            ("Owner", t.get("owner")),
            ("Objective", objective),
            ("Permitted sources", ", ".join(t.get("sources") or []) or "none"),
            ("Tools", ", ".join(t.get("tools") or []) or "none"),
            ("Budget", f"{t.get('budget_seconds')} seconds, {t.get('max_retries')} retries"),
            ("Deadline", t.get("deadline")),
            ("Expected output", f"{t.get('expected_output')} (checked against {t.get('evidence')})"),
            ("Ends when", str(t.get("termination")).replace("_", " ")),
        )
        listed = "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in terms)
        rows.append(f"<h3>{_e(t.get('task_id'))} ({_e(t.get('role'))}): {_e(t.get('state'))}</h3><dl>{listed}</dl>")
    if not rows:
        return ""
    return f"<section class='card'><details><summary>Tasks that were run ({len(rows)})</summary>{''.join(rows)}</details></section>"


def _steps_form(goal: str, steps: list[str]) -> str:
    lines = "\n".join(f"- {step}" for step in steps)
    note = lines[:NOTE_LIMIT]
    cut = f"<p role='status'>The note text is limited to {NOTE_LIMIT} characters, so the steps above are cut in it. Edit it before reviewing.</p>"
    cut = cut if len(lines) > NOTE_LIMIT else ""

    def field(name: str, label: str, value: str = "", kind: str = "text", extra: str = "required") -> str:
        return f"<p><label>{_e(label)}<br><input name='{name}' type='{kind}' value='{_e(value)}' {extra}></label></p>"

    return (
        "<form method='post' action='/goal/review' class='card'><h2>Two local steps</h2>"
        "<p class='muted'>One calendar event and one note on this computer. Nothing is sent to anyone. You review them before they run.</p>"
        + field("title", "Event title", goal[:TITLE_LIMIT], extra=f"maxlength='{TITLE_LIMIT}' required")
        + field("day", "Date", kind="date")
        + field("start", "Start (HH:MM)")
        + field("end", "End (HH:MM)")
        + field("zone", "Time zone", DEFAULT_ZONE)
        + field("note_title", "Note title", goal[:TITLE_LIMIT], extra=f"maxlength='{TITLE_LIMIT}' required")
        + f"<p><label>Note text<br><textarea name='note_text' rows='6' cols='60' maxlength='{NOTE_LIMIT}' required>{_e(note)}</textarea></label></p>{cut}"
        + "<p><button class='btn' type='submit'>Review these steps</button></p></form>"
    )


def _preview_page(link: Any, form: dict[str, str]) -> bytes:
    goal = " ".join(form.get("goal", "").split())
    outcome = " ".join(form.get("outcome", "").split())
    if outcome:
        goal = f"{goal}: {outcome}"
    if len(goal) > GOAL_LIMIT:
        return _document(_goal_form(), f"The goal and outcome are {len(goal)} characters; the limit is {GOAL_LIMIT}. Nothing was read: shorten them.")
    result = link.post(PREVIEW, {"goal": goal, "source_scope": _connected(link)}) if goal else None
    if result is None:
        return _document(_goal_form(goal), "The Core did not plan that. Nothing was read or changed.")
    if result.get("status") == "needs_clarification":
        return _document(_clarify(goal))
    steps = [str(step) for step in result.get("steps") or []]
    plan = "".join(f"<li>{_e(step)}</li>" for step in steps)
    return _document(
        f"<section class='card'><h2>{_e(goal)}</h2><ol>{plan}</ol></section>{_conflicts(result)}{_sources(result)}{_outcomes(result)}"
        f"{_tasks(result, goal)}{_work(goal)}{_steps_form(goal, steps) if steps else ''}"
    )


def _work(goal: str) -> str:
    """UC-004: the same goal handed to the local model to plan over registered tools, with visible steps, pause, stop and approvals."""
    return (
        f"<form method='post' action='/chat' class='card'>{_hidden({'q': goal, 'agent': '1'})}<h2>Work through it</h2>"
        "<p class='muted'>The local model plans the steps for this goal. Anything consequential waits for your approval.</p>"
        "<p><button class='btn' type='submit'>Work through it</button></p></form>"
    )


def _steps(values: dict[str, str]) -> list[dict[str, Any]]:
    """The two steps, built only from the form's fields, so the same fields always give the same steps."""
    return [
        {
            "action": "calendar.create",
            "payload": {
                "id": values["event_id"],
                "title": values["title"],
                "date": values["starts"],
                "fields": {"starts": values["starts"], "ends": values["ends"]},
            },
        },
        {
            "action": "notes.create",
            "payload": {"id": values["note_id"], "title": values["note_title"], "date": values["starts"], "fields": {"text": values["note_text"]}},
        },
    ]


def _step_content(step: dict[str, Any]) -> str:
    payload = step["payload"]
    fields = "".join(f"<dt>{_e(k)}</dt><dd style='white-space: pre-wrap'>{_e(v)}</dd>" for k, v in payload["fields"].items())
    return f"<dl><dt>title</dt><dd>{_e(payload['title'])}</dd>{fields}</dl>"


def _review_page(link: Any, form: dict[str, str]) -> bytes:
    zone = _zone_name(form.get("zone"))
    title, note_title = (" ".join(form.get(k, "").split()) for k in ("title", "note_title"))
    note_text = form.get("note_text", "").replace("\r\n", "\n").strip()
    if max(len(title), len(note_title)) > TITLE_LIMIT or len(note_text) > NOTE_LIMIT:
        return _document(_goal_form(), f"Titles are limited to {TITLE_LIMIT} characters and the note to {NOTE_LIMIT}. Nothing was saved.")
    refused = "Those steps are not complete or the time is not one exact time. Nothing was saved."
    if zone is None or not (title and note_title and note_text):
        return _document(_goal_form(), refused)
    starts, _, twice = _resolve(f"{form.get('day', '')}T{form.get('start', '')}", zone, None)
    ends, _, twice_end = _resolve(f"{form.get('day', '')}T{form.get('end', '')}", zone, None)
    if starts is None or ends is None or twice or twice_end or ends <= starts:
        return _document(_goal_form(), refused)
    values = {
        "event_id": "goal-" + uuid.uuid4().hex,
        "note_id": "goal-" + uuid.uuid4().hex,
        "title": title,
        "starts": starts.isoformat(),
        "ends": ends.isoformat(),
        "note_title": note_title,
        "note_text": note_text,
    }
    steps = _steps(values)
    checked = link.plan(steps)
    if checked is None:
        return _document(_goal_form(), "The Core did not accept those steps. Nothing was saved.")
    rows = "".join(
        f"<li><h3>{_e(NAMES.get(row.get('action'), row.get('action')))}</h3>{_step_content(steps[row['index']])}"
        f"<p>Effect: {_e(' '.join(EFFECTS.get(effect, effect) for effect in row.get('effects') or []))}</p></li>"
        for row in checked.get("steps") or []
    )
    return _document(
        f"<section class='card'><h2>Review before running</h2><p>Nothing has run yet.</p><ol>{rows}</ol></section>"
        "<form method='post' action='/goal/run' class='card'>"
        f"{_hidden({**values, 'plan_id': str(checked.get('plan_id', ''))})}"
        "<p><label><input type='checkbox' name='confirm' value='yes' required> I have reviewed these two steps. Run them.</label></p>"
        "<p><button class='btn' type='submit'>Run the two steps</button> <a href='/goal'>Cancel</a></p></form>"
    )


def _outcome(report: dict[str, Any], index: int, name: str) -> str:
    """One step's result. The run lists actions by name, and the two steps have different names."""
    for key, text in (("stuck", "Ran but could not be taken back"), ("uncertain", "Outcome unknown"), ("compensated", "Ran, then taken back")):
        if name in (report.get(key) or []):
            return text
    if name in (report.get("completed") or []):
        return "Done"
    approval = report.get("approval") or {}
    return "Waiting for your approval" if approval.get("step_index") == index else "Not run"


def _receipts(link: Any, plan_id: str) -> dict[int, dict[str, Any]]:
    """This run's receipts, by step index, from the newest receipt page."""
    prefix = f"@workflow:{hashlib.sha256(plan_id.encode()).hexdigest()}:"
    found = link.receipts_page() or {}
    rows = {}
    for row in found.get("receipts") or []:
        key = str(row.get("idempotency_key", ""))
        if key.startswith(prefix) and key[len(prefix) :].isdigit():
            rows[int(key[len(prefix) :])] = row
    return rows


def _run_page(link: Any, form: dict[str, str]) -> bytes:
    if form.get("confirm") != "yes" or any(not form.get(name) for name in (*STEP_FIELDS, "plan_id")):
        return _document(_goal_form(), "Not confirmed, so nothing ran.")
    values = {name: form[name].replace("\r\n", "\n") for name in STEP_FIELDS}
    steps = _steps(values)
    report = link.plan(steps, form["plan_id"])
    if report is None:
        return _document(_goal_form(), "The Core refused the run or did not answer. Check Actions before trying again.")
    receipts = _receipts(link, form["plan_id"])
    rows = []
    for index, step in enumerate(steps):
        row = receipts.get(index)
        receipt = (
            f"Receipt {_e(row.get('action_id'))}: {_e(row.get('status'))}, at {_e(row.get('at'))}, undo {_e(str(row.get('undo')).replace('_', ' '))}. "
            f"<a href='/actions?receipt={_e(row.get('action_id'))}'>Execution record</a>"
            if row
            else "No receipt for this step."
        )
        rows.append(f"<li><h3>{_e(NAMES[step['action']])}: {_e(_outcome(report, index, step['action']))}</h3>{_step_content(step)}<p>{receipt}</p></li>")
    return _document(
        f"<section class='card' role='status'><h2>Run result: {_e(str(report.get('status')).replace('_', ' '))}</h2><ol>{''.join(rows)}</ol>"
        "<p><a href='/actions'>Receipts and undo</a> · <a href='/calendar'>Calendar</a> · <a href='/goal'>Plan another goal</a></p></section>"
    )


def handle(path: str, form: dict[str, str], link: Any) -> bytes:
    """One form of the page. A refusal changes nothing and says so."""
    if link is None:
        return page(link)
    if path == "/goal/preview":
        return _preview_page(link, form)
    if path == "/goal/review":
        return _review_page(link, form)
    return _run_page(link, form)
