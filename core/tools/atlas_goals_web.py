"""The Goals page (UC-051): the owner's goals, the milestones of each, what proves them, and the one step to take next.

Everything shown is read from the Core on each visit. The Core picks what matters most: the local model from the owner's evidence, or else the fixed rules (the owner's priority, then the date), and says which; it counts progress.
"Prepare the next step" asks one ordinary question of the local model over the sources the owner allowed; the answer changes nothing until the owner links a source
from it or adds a milestone. Goal words travel in POST bodies, never in the address bar.
"""

from __future__ import annotations

import html
from typing import Any

import atlas_chat_web
import atlas_memory_web
from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS

from atlas_core.goals import MAX_TITLE, PRIORITIES, next_step_question

LIST, SAVE, CHANGE = "/v1/goals", "/v1/goals/save", "/v1/goals/change"
POST_PATHS = frozenset({"/goals/save", "/goals/change", "/goals/correct", "/goals/expiry", "/goals/prepare", "/goals/evidence"})
MILESTONE_CHANGES = {"complete": "Done", "reopen": "Reopen", "set_aside": "Set aside"}  # one-button changes
REASONS = {
    "priority_high": "you gave this goal high priority",
    "priority_medium": "this goal has medium priority",
    "priority_low": "this goal has low priority",
    "overdue": "its date has passed",
    "due_soon": "it is due within 7 days",
    "next_in_plan": "it is the next open milestone in your plan",
    "no_milestones": "it has no milestone yet",
    "model_chosen": "the local model chose it from your evidence",
}
FALLBACK_NOTES = {
    "model_unavailable": "the local model is not available",
    "invalid_choice": "the local model did not name exactly one of the steps it was given",
    "too_many_candidates": "there are too many open steps for the local model to compare",
    "too_long": "the open steps are too long for the local model to compare",
}
PROOF = {
    "none": "",
    "owner": "You marked this done. No evidence is linked.",
    "evidence": "Done, with evidence from your sources.",
    "evidence_lost": "You marked this done, but a linked source has changed or is no longer allowed. Remove that link, then link the current passage from its answer.",
}
CHANGED = "Nothing changed: the goal has changed since you opened it, or that entry is not valid. Review it and try again."
MARK_PARTS = 3


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _hidden(**fields: object) -> str:
    return "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())


def _priority_select(chosen: str) -> str:
    rows = "".join(f"<option value='{p}'{' selected' if p == chosen else ''}>{p}</option>" for p in PRIORITIES)
    return f"<label>Priority <select name='priority'>{rows}</select></label>"


def _ids(goal: dict[str, Any], **more: object) -> str:
    return _hidden(goal_id=goal["goal_id"], version=goal["plan_version"], **more)


def _title_and_due(title: str = "", due: str | None = None) -> str:
    return (
        f"<label>Milestone <input name='title' maxlength='{MAX_TITLE}' size='36' required value='{_e(title)}'></label> "
        f"<label>Date (optional) <input name='due' type='date' value='{_e(due or '')}'></label> "
    )


def _find(found: dict[str, Any], goal_id: str) -> dict[str, Any] | None:
    return next((goal for goal in found.get("goals") or [] if goal.get("goal_id") == goal_id), None)


def _named(goal: dict[str, Any], milestone_id: str | None) -> dict[str, Any] | None:
    return next((item for item in goal["milestones"] if item["milestone_id"] == milestone_id), None)


def _evidence(goal: dict[str, Any], item: dict[str, Any]) -> str:
    rows = []
    for index, link in enumerate(item["evidence"]):
        if link["state"] == "current":
            preview = link["preview"]
            words = f"<q>{_e(preview['text'])}</q>{' (shortened)' if preview['truncated'] else ''}"
            if "source" in link:  # UC-051: the actual source passage, read again through its answer's citation
                words += f" <a href='/source?task={_e(link['source']['task_id'])}&amp;n={link['source']['citation_index']}'>Show source</a>"
        else:
            words = (
                f"Unavailable: the {_e(link['source_type'])} source linked on {_e(link['linked_at'][:10])} has changed or is no longer allowed, "
                "so its words are not shown. Remove this link, then link the passage again from its current answer."
            )
        rows.append(
            f"<li>{words} <small>From {_e(link['source_type'])}, linked {_e(link['linked_at'][:10])}.</small>"
            f"<form method='post' action='/goals/change'>{_ids(goal, change='unlink_evidence', milestone_id=item['milestone_id'], evidence_index=index)}"
            "<button type='submit'>Remove link</button></form></li>"
        )
    return f"<details><summary>Evidence ({len(rows)})</summary><ul>{''.join(rows)}</ul></details>" if rows else ""


def _milestone(goal: dict[str, Any], item: dict[str, Any]) -> str:
    due = {"overdue": f"Overdue: {item['due']}.", "soon": f"Due soon: {item['due']}."}.get(item["due_state"], f"Date: {item['due']}." if item["due"] else "")
    buttons = "".join(
        f"<form method='post' action='/goals/change'>{_ids(goal, change=change, milestone_id=item['milestone_id'])}<button type='submit'>{label}</button></form>"
        for change, label in MILESTONE_CHANGES.items()
        if (change == "reopen") != (item["state"] == "open")
    )
    earlier = "".join(f"<li>{_e(old['title'])} <small>(replaced {_e(old['replaced_at'][:10])})</small></li>" for old in item["earlier"])
    hidden = item.get("earlier_hidden", 0)
    if hidden:
        earlier += f"<li class='muted'>{hidden} older {'entry is' if hidden == 1 else 'entries are'} not shown.</li>"
    return (
        f"<li><strong>{_e(item['title'])}</strong> <small>{_e(' '.join(part for part in (due, PROOF[item['proof']]) if part))}</small>"
        f"{_evidence(goal, item)}<div class='one-by-one'>{buttons}</div>"
        f"<details><summary>Correct</summary><form method='post' action='/goals/change'>{_ids(goal, change='edit_milestone', milestone_id=item['milestone_id'])}"
        f"{_title_and_due(item['title'], item['due'])}<button type='submit'>Save</button></form>"
        f"{'<p>Earlier wording</p><ul>' + earlier + '</ul>' if earlier else ''}</details></li>"
    )


def _progress(goal: dict[str, Any]) -> str:
    counts = goal["progress"]
    if not counts["total"]:
        return "<p class='muted'>No milestones yet.</p>"
    return (
        f"<p><progress max='{counts['total']}' value='{counts['done']}' aria-label='Milestones done'></progress> "
        f"{counts['done']} of {counts['total']} milestones done, {counts['with_evidence']} with evidence.</p>"
    )


def _goal(goal: dict[str, Any]) -> str:
    shown = [item for item in goal["milestones"] if item["state"] != "set_aside"]
    aside = [item for item in goal["milestones"] if item["state"] == "set_aside"]
    memory = _hidden(memory_id=goal["goal_id"], version=goal["text_version"])
    expires = goal["expires_at"]
    remove = "<button type='submit' name='clear' value='yes'>Remove expiry</button>" if expires else ""
    set_aside = f"<details><summary>Set aside ({len(aside)})</summary><ul>{''.join(_milestone(goal, item) for item in aside)}</ul></details>" if aside else ""
    return (
        f"<section class='card' id='{_e(goal['goal_id'])}'><h2>{_e(goal['text'])}</h2>"
        f"<p class='muted'>Priority: {_e(goal['priority'])}. {'Expires ' + _e(expires) + '.' if expires else 'No expiry.'}</p>{_progress(goal)}"
        f"<ul>{''.join(_milestone(goal, item) for item in shown)}</ul>{set_aside}"
        f"<form method='post' action='/goals/change'>{_ids(goal, change='add_milestone')}{_title_and_due()}<button type='submit'>Add milestone</button></form>"
        "<details><summary>Priority, wording and expiry</summary>"
        f"<form method='post' action='/goals/change'>{_ids(goal, change='priority')}{_priority_select(goal['priority'])} <button type='submit'>Save priority</button></form>"
        f"<form method='post' action='/goals/correct'>{memory}<label>Goal <input name='text' size='48' maxlength='2000' required value='{_e(goal['text'])}'></label> "
        "<button type='submit'>Save correction</button></form>"
        f"<form method='post' action='/goals/expiry'>{memory}{_hidden(expires_reviewed=expires or '')}"
        f"<label>Expires on <input name='expires' type='datetime-local'></label> <button type='submit'>Set expiry</button>{remove}</form>"
        f"<form method='post' action='/memory/delete'>{memory}<button type='submit' class='ghost'>Delete this goal…</button></form></details></section>"
    )


def _prepare_form(goal: dict[str, Any], milestone_id: str | None, label: str) -> str:
    return (
        f"<form method='post' action='/goals/prepare'>{_ids(goal, milestone_id=milestone_id or '')}<button class='btn' type='submit'>{label}</button></form>"
        "<p class='muted'>The local model reads only the sources you allowed. Nothing is changed.</p>"
    )


def _focus(found: dict[str, Any]) -> str:
    """The one place to act next, and why the Core chose it."""
    focus = found.get("focus")
    goal = _find(found, focus["goal_id"]) if focus else None
    if focus is None or goal is None:
        return "<p class='quiet-day'>Every milestone is done. Add a milestone or a goal to continue.</p>"
    item = _named(goal, focus.get("milestone_id"))
    why = " and ".join(REASONS[reason] for reason in focus["reasons"])
    title = item["title"] if item else "Add the first milestone"
    return (
        f"<section class='card'><h2>Next: {_e(title)}</h2><p>For your goal: {_e(goal['text'])}</p><p class='muted'>Chosen because {_e(why)}.</p>"
        + (f"<p class='muted'>Atlas's fixed rule chose this because {_e(FALLBACK_NOTES[focus['fallback']])}.</p>" if "fallback" in focus else "")
        + f"{_prepare_form(goal, item['milestone_id'] if item else None, 'Prepare the next step')}</section>"
    )


def _citation_rows(task_id: str, answer: dict[str, Any], found: dict[str, Any], chosen: str) -> str:
    """Each source passage of one answer, with the milestone it can be linked to."""
    options = "".join(
        f"<option value='{_e('|'.join((goal['goal_id'], str(goal['plan_version']), item['milestone_id'])))}'{' selected' if item['milestone_id'] == chosen else ''}>"
        f"{_e(item['title'])} ({_e(goal['text'][:60])})</option>"
        for goal in found["goals"]
        for item in goal["milestones"]
        if item["state"] != "set_aside"
    )
    citations = answer.get("citations") or []
    if not citations:
        return "<p class='muted'>That answer cites no source, so there is no evidence to link.</p>"
    if not options:
        return "<p class='muted'>Add a milestone first; then a source can be linked to it.</p>"
    return "".join(
        f"<form method='post' action='/goals/evidence'>{_hidden(task_id=task_id, n=index, source_version=item['evidence']['version_sha256'])}"
        f"<p><q>{_e(item.get('quote') or 'A passage of this source')}</q> <small>From {_e(item['evidence']['source_type'])}. "
        f"<a href='/source?task={_e(task_id)}&amp;n={index}'>Show source</a></small></p>"
        f"<label>Milestone <select name='milestone'>{options}</select></label> <button type='submit' name='change' value='link_evidence'>Link as evidence</button>"
        "<button type='submit' name='change' value='complete'>Link and mark done</button></form>"
        for index, item in enumerate(citations)
    )


def _prepared(link: Any, found: dict[str, Any], goal: dict[str, Any]) -> str:
    """The prepared next step of one goal: the question that was asked, and its answer once it is there."""
    held = goal.get("prepared")
    record = link.task(held["task_id"], "") if held else None
    if held is None or record is None:  # nothing prepared, or the owner deleted that question
        return ""
    task_id, item = held["task_id"], _named(goal, held.get("milestone_id"))
    head = f"<section class='card' id='prepared'><h2>Prepared next step</h2><p class='muted'>For {_e(item['title'] if item else goal['text'])}</p>"
    if record.get("state") not in atlas_chat_web.TERMINAL:
        return head + "<p role='status'>Atlas is reading your sources and preparing this.</p><p><a href='/goals'>Refresh</a></p></section>"
    more = f"<p><a href='/home?task={_e(task_id)}'>Open the full reply and its sources</a></p>"
    answer = link.task(task_id, "answer") or {}
    if not answer.get("answer"):
        return head + f"<p>No written step could be prepared.</p>{more}</section>"
    add = f"<form method='post' action='/goals/change'>{_ids(goal, change='add_milestone')}{_title_and_due()}<button type='submit'>Add as milestone</button></form>"
    return (
        f"{head}<p class='reply'>{_e(answer['answer'])}</p><p class='muted'>Written by the local model. Check it before you act.</p>"
        f"{_citation_rows(task_id, answer, found, held.get('milestone_id') or '')}{add}{more}</section>"
    )


def _from_question(link: Any, found: dict[str, Any], task_id: str) -> str:
    """The sources of one finished question, offered as evidence. Opened from the answer on Home."""
    record = link.task(task_id, "") if atlas_chat_web.TASK_ID.fullmatch(task_id) else None
    if record is None:
        return ""
    if record.get("temporary"):
        return "<p class='card' role='status'>A temporary chat cannot be used as evidence: nothing from it is saved.</p>"
    rows = _citation_rows(task_id, link.task(task_id, "answer") or {}, found, "")
    return f"<section class='card'><h2>Evidence from your question</h2>{atlas_chat_web._asked(task_id, record)}{rows}</section>"


def _new_goal() -> str:
    return (
        "<form method='post' action='/goals/save' class='card'><h2>Add a goal</h2>"
        "<label>Goal <input name='text' size='48' maxlength='2000' required></label> "
        f"{_priority_select('medium')} <label>Expires (optional) <input name='expires' type='datetime-local'></label>"
        "<label>Milestones, one on each line (optional)<textarea name='milestones' rows='3'></textarea></label>"
        "<button class='btn' type='submit'>Save goal</button></form>"
    )


def page(link: Any, notice: str = "", task_id: str = "") -> bytes:
    """Render the goals page with its list, an optional notice and an optional selected task."""
    found = link.fetch(LIST) if link is not None else None
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    if found is None:
        body = "<p role='alert'>Goals are unavailable: the Core is not connected.</p>"
    elif not found["goals"]:
        body = empty_state("No goals yet", "Add one below. Atlas keeps it on this computer and shows what to do next.") + _new_goal()
    else:
        more = "<p class='muted'>Only the 200 most recently changed goals are shown.</p>" if found["truncated"] else ""
        body = (
            (_from_question(link, found, task_id) if task_id else "")
            + "".join(_prepared(link, found, goal) for goal in found["goals"])
            + _focus(found)
            + "".join(_goal(goal) for goal in found["goals"])
            + more
            + _new_goal()
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas goals</title><style>" + _CSS + "</style></head><body>" + open_shell("today") + "<div class='content-head'><h1>Goals</h1></div>"
        f"{alert}{body}" + close_shell() + "</body></html>"
    ).encode()


def today_line(link: Any) -> str:
    """Today: the one goal step that matters most now, or nothing when there is no open goal."""
    found = link.fetch(LIST) if link is not None else None
    focus = (found or {}).get("focus")
    goal = _find(found, focus["goal_id"]) if found and focus else None
    if goal is None:
        return ""
    item = _named(goal, focus.get("milestone_id"))
    return f"<h2>Your goal</h2><p><a href='/goals'>{_e(item['title'] if item else goal['text'])}</a> <small>{_e(goal['text']) if item else 'no milestone yet'}</small></p>"


def _save(form: dict[str, str], link: Any) -> str:
    text = form.get("text", "").strip()  # the owner's spacing is kept; only the ends are trimmed
    titles = [line for line in (line.strip() for line in form.get("milestones", "").splitlines()) if line]
    if broken := atlas_memory_web._broken(("goal", text), *(("milestone", title) for title in titles)):
        return f"Nothing was saved: {broken}"
    if long := next((title for title in titles if len(title) > MAX_TITLE), None):
        return f"Nothing was saved: a milestone is {len(long)} characters and the limit is {MAX_TITLE}."
    body: dict[str, Any] = {"text": text, "priority": form.get("priority", "medium"), "milestones": [{"title": title} for title in titles]}
    if form.get("expires"):
        expires = atlas_memory_web._expiry(form["expires"])
        if expires is None:
            return "Nothing was saved: the expiry is not a date and time."
        body["expires_at"] = expires
    return "Goal saved." if text and link.post(SAVE, body) else "Nothing was saved. Check the goal and its expiry."


def _change(form: dict[str, str], link: Any) -> str:
    body: dict[str, Any] = {"goal_id": form.get("goal_id", ""), "expected_version": int(form["version"]), "change": form.get("change", "")}
    if broken := atlas_memory_web._broken(("milestone", form.get("title", "").strip())):
        return f"Nothing changed: {broken}"
    for name in ("priority", "milestone_id", "due"):
        if form.get(name):
            body[name] = form[name]
    if form.get("title"):
        body["title"] = form["title"].strip()
    if form.get("evidence_index", "").isdigit():
        body["evidence_index"] = int(form["evidence_index"])
    return "Saved." if link.post(CHANGE, body) else CHANGED


def _link_evidence(form: dict[str, str], link: Any) -> str:
    parts = form.get("milestone", "").split("|")
    if len(parts) != MARK_PARTS or not parts[1].isdigit() or not form.get("n", "").isdigit() or form.get("change") not in ("link_evidence", "complete"):
        return CHANGED
    citation = {"task_id": form.get("task_id", ""), "citation_index": int(form["n"]), "expected_version": form.get("source_version", "")}
    body = {"goal_id": parts[0], "expected_version": int(parts[1]), "change": form["change"], "milestone_id": parts[2], "citation": citation}
    if link.post(CHANGE, body) is None:
        return (
            "Nothing was linked. Either the goal changed after that answer was prepared, the answer's source version has changed since, "
            "or its source is no longer allowed. Open the goal again, then link the passage from the current answer."
        )
    return "Evidence linked." if form["change"] == "link_evidence" else "Evidence linked and milestone marked done."


def _prepare(form: dict[str, str], link: Any) -> str:
    goal = _find(link.fetch(LIST) or {}, form.get("goal_id", ""))
    milestone_id = form.get("milestone_id") or None
    if goal is None or goal["plan_version"] != int(form["version"]) or (milestone_id and _named(goal, milestone_id) is None):
        return CHANGED
    task_id = atlas_chat_web.start(link, next_step_question(goal, milestone_id))
    if task_id is None:
        return "The Core did not take the question. Allow at least one source in Settings, then try again."
    # the question was built from this listing: its goal text version is the one the Core must still find current
    body = {
        "goal_id": goal["goal_id"],
        "expected_version": goal["plan_version"],
        "text_version": goal["text_version"],
        "change": "prepared",
        "task_id": task_id,
    }
    if milestone_id:
        body["milestone_id"] = milestone_id
    return "" if link.post(CHANGE, body) else CHANGED


def _memory_change(path: str, form: dict[str, str], link: Any) -> str:
    """The goal's own words and expiry: the same Core routes as any saved fact, so its history and rules are the same."""
    body: dict[str, Any] = {"memory_id": form.get("memory_id", ""), "expected_version": int(form["version"])}
    if path == "/goals/correct":
        text = form.get("text", "").strip()
        if broken := atlas_memory_web._broken(("goal", text)):
            return f"Nothing changed: {broken}"
        return "Correction saved." if text and link.post(atlas_memory_web.CORRECT, {**body, "text": text}) else CHANGED
    expires = None if form.get("clear") else atlas_memory_web._expiry(form.get("expires", ""))
    if expires is None and not form.get("clear"):
        return "Nothing changed: choose a date and time first."
    body |= {"expires_at": expires, "reviewed_expiry": {"expires_at": form.get("expires_reviewed") or None}}
    return ("Expiry saved." if expires else "Expiry removed.") if link.post(atlas_memory_web.EXPIRY, body) else CHANGED


def handle(path: str, form: dict[str, str], link: Any) -> bytes:
    """One form of the page. A refusal changes nothing and says so."""
    if link is None:
        return page(link)
    if path == "/goals/save":
        return page(link, _save(form, link))
    if path == "/goals/evidence":
        return page(link, _link_evidence(form, link))
    if not form.get("version", "").isdigit():
        return page(link, CHANGED)
    if path == "/goals/change":
        return page(link, _change(form, link))
    return page(link, _prepare(form, link) if path == "/goals/prepare" else _memory_change(path, form, link))
