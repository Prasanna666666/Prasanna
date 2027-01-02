"""Small owner-initiated practice card for Home, not a separate navigation or chat silo.

The Home host must authenticate every POST and bind the session ID to its verified
owner and active chat. All text is posted, escaped, and retained only in the ephemeral
practice session. No endpoint sends messages.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from typing import Any

from atlas_core.rehearsal import KINDS, MAX_FEEDBACK, MAX_GOAL, MAX_NOTES, MAX_REPLY, MAX_ROUNDS, PracticeEvidence, PracticeSetup, PracticeTurn, PracticeView

START = "/home/practice/start"
REPLY = "/home/practice/reply"
NOTES = "/home/practice/notes"
END = "/home/practice/end"
POST_PATHS = (START, REPLY, NOTES, END)
CORE_PATH = "/v1/practice"
MAX_FORM_BYTES = 16 * 1024
_MAX_SOURCE_CHOICES = 4


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _task_field(task_id: str) -> str:
    return f"<input type='hidden' name='home_task' value='{_e(task_id)}'>" if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id) else ""


def _hidden(view: PracticeView, task_id: str = "") -> str:
    return f"<input type='hidden' name='session_id' value='{_e(view.session_id)}'><input type='hidden' name='revision' value='{view.revision}'>" + _task_field(
        task_id
    )


def start_card(selection_summary: str = "No source selected; only your typed goal will be used.", *, choices: str = "", task_id: str = "") -> str:
    """The host supplies an accurate summary of its explicit, reviewed source selection."""
    kinds = "".join(f"<option value='{_e(kind)}'>{_e(kind.capitalize())}</option>" for kind in KINDS)
    return (
        "<section class='card' aria-label='Conversation practice'><h2>Practice a conversation</h2>"
        "<p>Rehearse with your local model before the real conversation. Nothing is sent or saved to memory.</p>"
        f"<p class='muted'>{_e(selection_summary)}</p><form method='post' action='{START}'>{_task_field(task_id)}"
        f"<label>Practice type <select name='kind'>{kinds}</select></label>"
        f"<label>Your goal <textarea name='goal' required maxlength='{MAX_GOAL}' rows='2'></textarea></label>"
        f"{choices}<button type='submit' class='btn'>Start practice</button></form></section>"
    )


def _sources(items: tuple[PracticeEvidence, ...], title: str, task_id: str = "") -> str:
    if not items:
        return ""
    rows = []
    for number, item in enumerate(items, 1):
        ref = item.reference
        span = ref["span"]
        locator = ref["locator"]
        rows.append(
            f"<li><strong>Source {number}:</strong> <q>{_e(item.excerpt)}</q><br><small>{_e(item.label)} · {_e(ref['source_type'])} · "
            f"selected span {_e(span['start'])}–{_e(span['end'])} · version {_e(ref['version_sha256'])} · locator {_e(json.dumps(locator, ensure_ascii=False))}</small></li>"
        )
    original = (
        f"<p><a href='/home?task={_e(task_id)}'>Return to the original answer and its source links</a></p>"
        if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id)
        else ""
    )
    return f"<details><summary>{_e(title)}</summary><ol>{''.join(rows)}</ol>{original}</details>"


def _recap(view: PracticeView) -> str:
    past = view.turns[:-1]
    if not past:
        return ""
    rows = []
    for index, turn in enumerate(past, 1):
        feedback = f"<p>Coach suggestion: {_e(turn.feedback)}</p>" if turn.feedback else ""
        adjustment = f"<p>Practice adjustment: {_e(turn.adjustment)}</p>" if turn.adjustment else ""
        rows.append(f"<li><strong>Round {index}</strong><p>{_e(turn.question)}</p>{feedback}<p>Your reply: {_e(turn.answer)}</p>{adjustment}</li>")
    return f"<details><summary>Earlier practice rounds ({len(rows)})</summary><ol>{''.join(rows)}</ol></details>"


def _next_reply(view: PracticeView, task_id: str) -> str:
    if view.finished:
        return "<p>Practice complete. Review or edit your notes, then close the session.</p>"
    current = view.turns[-1]
    final_round = len(view.turns) == MAX_ROUNDS
    button = "Get wrap-up coaching" if final_round else "Get feedback and continue"
    adjustment = "Change the wrap-up (optional)" if final_round else "Change the next round (optional)"
    return (
        f"<p class='practice-question'><strong>Simulated question:</strong> {_e(current.question)}</p>"
        f"<form method='post' action='{REPLY}'>{_hidden(view, task_id)}"
        f"<label>Your practice reply <textarea name='answer' maxlength='{MAX_REPLY}' required rows='3'></textarea></label>"
        f"<label>{adjustment} <textarea name='adjustment' maxlength='{MAX_FEEDBACK}' rows='2' "
        "placeholder='More challenging, shorter, focus on a different angle…'></textarea></label>"
        f"<button type='submit' class='btn'>{button}</button></form>"
    )


def _notes(view: PracticeView, current: PracticeTurn, task_id: str) -> str:
    suggestions = (
        f"<details><summary>Coach's optional preparation suggestions (not verified claims)</summary><p>{_e(current.note_suggestions)}</p></details>"
        if current.note_suggestions
        else ""
    )
    prepared = f"<details><summary>Latest evidence-based note material</summary><p>{_e(current.draft_notes)}</p></details>" if current.draft_notes else ""
    first = _sources(view.turns[0].cited, "Checked excerpts used in your starting notes (round 1)", task_id)
    return (
        "<h3>Your preparation notes</h3><p class='muted'>Starting notes contain only checked excerpts or your typed goal. "
        "Coach suggestions are separate and not verified claims. Your edits are not re-verified and are kept for this practice only.</p>"
        f"{first}{prepared}{suggestions}<form method='post' action='{NOTES}'>{_hidden(view, task_id)}"
        f"<label>Notes <textarea name='notes' maxlength='{MAX_NOTES}' rows='4'>{_e(view.notes)}</textarea></label>"
        "<button type='submit'>Keep edits</button></form>"
    )


def practice_card(view: PracticeView, task_id: str = "") -> str:
    """Render only an owner-current view returned by the Core. The host must not cache it after permission changes."""
    if not view.turns:
        return "<section class='card'><p role='status'>Preparing the first simulated question…</p></section>"
    current = view.turns[-1]
    round_label = f"Wrap-up after {MAX_ROUNDS} rounds" if view.finished else f"Round {len(view.turns)} of {MAX_ROUNDS}"
    feedback = f"<h3>Coach feedback (suggestion)</h3><p>{_e(current.feedback)}</p>" if current.feedback else ""
    source_info = _sources(current.cited, "Exact checked excerpts supporting this round's note material", task_id)
    if view.selected_evidence and not current.cited:
        source_info = "<p class='muted'>The model supplied no checked citations for this suggestion.</p>"
    return (
        f"<section class='card' aria-label='Conversation practice'><header><h2>{_e(view.setup.kind.capitalize())} practice</h2>"
        f"<p>{_e(round_label)} · {_e(view.setup.goal)}</p></header>"
        "<p class='muted'>Simulation and coaching are suggestions, not facts about the real counterpart. Only your selected context is used. "
        f"Nothing is sent or stored in memory. Up to {MAX_ROUNDS} questions plus one final coaching response; the model uses up to two recent rounds. Sessions expire after 30 minutes.</p>"
        f"{_sources(view.selected_evidence, 'Selected source excerpts', task_id)}{_recap(view)}{feedback}{source_info}"
        f"{_next_reply(view, task_id)}{_notes(view, current, task_id)}"
        f"<form method='post' action='{END}'>{_hidden(view, task_id)}<button type='submit' class='ghost'>Close practice and discard</button></form></section>"
    )


def handle_post(
    path: str,
    form: dict[str, str],
    view: PracticeView,
    reply: Callable[[int, str, str], PracticeView],
    edit_notes: Callable[[int, str], PracticeView],
    close: Callable[[int], None],
) -> str:
    """Dedicated POST dispatcher after the host authenticates the owner and selects its current session.

    The view is re-read by the host just before dispatch. Neither an unrecognised session
    ID nor a stale revision is permitted to mutate or close the session.
    """
    if form.get("session_id") != view.session_id or form.get("revision") != str(view.revision):
        return "<p role='alert'>This practice changed. Open the current practice card and try again.</p>"
    if path == REPLY:
        return practice_card(reply(view.revision, form.get("answer", ""), form.get("adjustment", "")))
    if path == NOTES:
        return practice_card(edit_notes(view.revision, form.get("notes", "")))
    if path == END:
        close(view.revision)
        return "<p role='status'>Practice closed. Session and preparation notes discarded.</p>"
    return "<p role='alert'>This practice action is not available.</p>"


def _view_from_wire(raw: dict[str, Any]) -> PracticeView:
    session = raw["session"]
    turns = tuple(
        PracticeTurn(
            t["question"],
            t["feedback"],
            t["draft_notes"],
            t["answer"],
            t["adjustment"],
            tuple(PracticeEvidence(**item) for item in t["cited"]),
            t.get("note_suggestions", ""),
        )
        for t in session["turns"]
    )
    return PracticeView(
        session["session_id"],
        session["revision"],
        PracticeSetup(**session["setup"]),
        turns,
        session["notes"],
        tuple(PracticeEvidence(**item) for item in session["selected_evidence"]),
        session["finished"],
    )


def _choices(answer: dict[str, Any] | None) -> str:
    """Every candidate is opt-in. The Core checks the exact reference with current policy again."""
    rows = []
    for cite in (answer or {}).get("citations", []):
        if len(rows) >= _MAX_SOURCE_CHOICES:
            break
        if not isinstance(cite, dict) or not isinstance(cite.get("evidence"), dict) or not isinstance(cite.get("quote"), str):
            continue
        evidence, quote = cite["evidence"], cite["quote"]
        span = evidence.get("span", {})
        if not isinstance(span, dict) or not all(type(span.get(k)) is int for k in ("start", "end")):
            continue
        if not 0 < span["end"] - span["start"] <= MAX_REPLY or not quote:
            continue
        value = _e(json.dumps(evidence, ensure_ascii=False))
        rows.append(f"<label><input type='checkbox' name='source_{len(rows)}' value='{value}'>Use cited excerpt: {_e(quote)}</label>")
    return "<fieldset><legend>Optional context from this answer (unchecked by default)</legend>" + "".join(rows) + "</fieldset>" if rows else ""


def remote_card(state: dict[str, Any] | None, answer: dict[str, Any] | None = None, task_id: str = "") -> tuple[str, bool]:
    """The Home host displays a collapsed start card or an active practice beside the ordinary conversation."""
    if state is None:
        return "", False
    if state.get("state") == "idle":
        return start_card(choices=_choices(answer), task_id=task_id), False
    try:
        if state.get("state") == "active":
            return practice_card(_view_from_wire(state), task_id), True
    except (TypeError, KeyError, ValueError):
        pass
    return "<p role='alert'>Practice state is unavailable. No practice content is shown.</p>", False


def wire_post(path: str, form: dict[str, str]) -> dict[str, Any]:
    """Use a closed operation and explicit selected refs. Unknown inputs cannot become tasks or actions."""
    if path == START:
        refs = [json.loads(form[f"source_{n}"]) for n in range(_MAX_SOURCE_CHOICES) if f"source_{n}" in form]
        return {"operation": "start", "kind": form.get("kind"), "goal": form.get("goal"), "selected": refs}
    operation = {REPLY: "reply", NOTES: "notes", END: "end"}[path]
    payload = {"operation": operation, "session_id": form.get("session_id"), "revision": int(form.get("revision", ""))}
    if path == REPLY:
        payload |= {"answer": form.get("answer", ""), "adjustment": form.get("adjustment", "")}
    if path == NOTES:
        payload["notes"] = form.get("notes", "")
    return payload
