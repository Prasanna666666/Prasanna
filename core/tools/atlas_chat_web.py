"""The home page's chat: a question goes to the Core as a task (POST /v1/tasks). The Core checks permissions, the specialists read the
owner's sources, and the local model writes a cited answer. While the task runs the page refreshes. If no model is installed the Core
answers with the matching passages instead, labelled as such. Everything shown is escaped."""

from __future__ import annotations

import html
import re
import uuid
from typing import Any
from urllib.parse import quote, quote_plus

import atlas_memory_web
from atlas_consent_web import active_sources
from atlas_core_link import CONSENT_PATH

from atlas_core.task_outcome import NEXT_STEP_TEXT, OUTCOMES, outcome_of
from atlas_core.tasks import progress

TASK_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
SOURCES = ["documents", "mail", "photos"]  # the Core grants only what the owner allowed; anything else is refused by the Core
TERMINAL = frozenset({"completed", "partially_completed", "failed", "cancelled", "expired"})
REFRESH_SECONDS = 3
QUESTION_LIMIT = 500
LIMITATION_TEXT = {
    "attachments_not_searched": "attachments were not searched",
    "source_type_not_searched": "a source type was not searched",
    "language_unmeasured": "the language could not be measured",
    "language_unsupported": "the language is not supported",
    "low_confidence": "low confidence",
    "figures_unproven": "some figures could not be checked",
    "dates_unproven": "some dates could not be checked",
    "context_truncated": "some sources were too long and were cut",
    "partial_work": "the search was only partly done",
    "answer_withheld": "the answer was withheld",
    "task_stopped_no_answer": "the task stopped before an answer",
    "sensitive_items_excluded": "some sensitive items were left out",
    "status_unproven": "the status could not be checked",
    "sources_disagree": "the sources state different figures",
}
VERIFY_TEXT = {"verified": "verified", "partially_verified": "partially verified", "unverified": "not verified", "failed": "verification failed"}


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def length_notice(question: str) -> str | None:
    """A question over the limit is refused with this notice; it is never cut short and sent (UC-013)."""
    count = len(question.strip())
    if count <= QUESTION_LIMIT:
        return None
    return f"Your question is {count} characters. The limit is {QUESTION_LIMIT}. Nothing was sent: shorten it and ask again."


def _connected(link: Any) -> list[str]:
    """The sources the owner has connected. Asking only these keeps their saved facts usable; the Core still checks every permission."""
    fetch = getattr(link, "fetch", None)
    allowed = active_sources(fetch(CONSENT_PATH)) if fetch is not None else set()
    return [source for source in SOURCES if source in allowed] or SOURCES


def start(link: Any, question: str) -> str | None:
    """Submit the question as a task. Returns the task id, or None when the question is empty or too long, or the Core refused or did not answer."""
    text = question.strip()
    if not text or length_notice(text):
        return None
    body = {"objective": text, "source_scope": _connected(link), "budget": {"max_seconds": 120, "max_retries": 1}, "idempotency_key": uuid.uuid4().hex}
    reply = link.post("/v1/tasks", body) if link is not None else None
    return str(reply["task_id"]) if reply and reply.get("task_id") else None


def _where(locator: Any) -> str:
    """DOC-04: the page (or block) the passage is on, from the Core's locator; nothing is shown when the Core gave none."""
    if not isinstance(locator, dict):
        return ""
    if locator.get("kind") == "page" and type(locator.get("page")) is int:
        return f" · page {_e(locator['page'])}"
    if locator.get("kind") == "block" and type(locator.get("block")) is int:
        return f" · block {_e(locator['block'])}"
    return ""


def _file(item: dict[str, Any]) -> str:
    """The file a passage or citation came from, as the Core names it (file_name); nothing is shown when the Core gave none."""
    name = item.get("file_name")
    return f"{_e(name)} · " if isinstance(name, str) and name else ""


def _review_link(item: dict[str, Any]) -> str:
    """UC-L05: a document citation links to the owner review page, searching for its own words, so a recognised page can be checked."""
    evidence = item.get("evidence") or {}
    quote = item.get("quote")
    if evidence.get("source_type") != "documents" or not isinstance(quote, str) or not quote.strip():
        return ""
    words = quote.strip()[:200]
    return f" · <a href='/attachments/review?q={quote_plus(words)}'>Review this page</a>"


def _citations(answer: dict[str, Any], task_id: str = "") -> str:
    items = answer.get("citations") or []
    if not items:
        return ""
    rows = "".join(
        f"<li><span class='quote' style='white-space: pre-wrap'>{_e(item.get('quote') or '')}</span><small>{_file(item)}{_where((item.get('evidence') or {}).get('locator'))}{_review_link(item)}<br><a href='/source?task={_e(task_id)}&amp;n={index}'>Why / show source</a></small></li>"  # DOC-04: the quote keeps its line breaks and spacing
        for index, item in enumerate(items)
        if isinstance(item, dict)
    )
    return f"<h2>Sources</h2><ol class='citations'>{rows}</ol>"


def _answer_coverage(answer: dict[str, Any]) -> str:
    """UC-L26: the per-source coverage saved with a model-written answer (its own record, never the live index): each source not fully read, with counts."""
    coverage = answer.get("coverage")
    if not isinstance(coverage, dict):
        return ""
    items = []
    for entry in coverage.get("sources") or []:
        if not isinstance(entry, dict):
            continue
        searched, total = entry.get("searched") or 0, entry.get("total")
        # UC-L26: a completed source is shown with the incomplete ones, so the answer says what was read in full
        text = "fully checked" if entry.get("state") == "complete" else ("not searched" if not searched else "not finished")
        items.append(f"{_e(entry.get('source_type'))}: {text} ({_e(searched)} of {_e(total)} checked)")
    return _limits(items)


def _limits(items: list[str]) -> str:
    return f"<h2>Limits</h2><ul class='limits'>{''.join(f'<li>{item}</li>' for item in items)}</ul>" if items else ""


def _missing(answer: dict[str, Any]) -> str:
    """What the answer could not use: sources not searched, withheld, or started with no result recorded, and the checks that failed."""
    items = []
    for key, text in (("not_searched", "not searched"), ("withheld_sources", "withheld"), ("search_attempted_sources", "search started, no result recorded")):
        for item in answer.get(key) or []:
            if isinstance(item, dict):
                items.append(f"{_e(item.get('source_type'))}: {text} ({_e(item.get('reason_code'))})")
    status = VERIFY_TEXT.get((answer.get("verification") or {}).get("status"))
    if status:
        items.insert(0, f"Checking: {_e(status)}")
    items.extend(_e(LIMITATION_TEXT.get(code, str(code).replace("_", " "))) for code in answer.get("limitations") or [])
    return _limits(items)


def _coverage(found: dict[str, Any]) -> str:
    """Sources that were not fully read, so an incomplete search is never presented as complete."""
    items = []
    for entry in found.get("coverage") or []:
        if isinstance(entry, dict) and not entry.get("complete"):
            searched = entry.get("searched") or 0
            text = "not searched" if not searched else "not finished"
            items.append(f"{_e(entry.get('source_type'))}: {text} ({_e(searched)} of {_e(entry.get('total'))} checked)")
    return _limits(items)


SHORTLIST_CAP = 20  # mirrors atlas_core.service.LIBRARY_LIMIT (a test keeps them equal): the ranked shortlist the Core returns
EXCERPT_LIMIT = 300  # mirrors the Core's excerpt cut (service._library_results); a longer passage is shown cut
EXCERPT_CUT = f"Excerpts are cut at {EXCERPT_LIMIT} characters."


def _found(found: dict[str, Any]) -> str:
    """PRD-Q09 / PRD-Q13: the search without a model shows a ranked shortlist, and says so, and says when an excerpt was cut."""
    results = [hit for hit in found.get("results", []) if isinstance(hit, dict)]
    cut = any(
        hit.get("excerpt_cut") is True or ("excerpt_cut" not in hit and len(str(hit.get("excerpt") or "")) >= EXCERPT_LIMIT) for hit in results
    )  # the Core's flag decides when it sends one; the length is used only for a Core that does not
    shortlist = f"The ranked shortlist shows up to {SHORTLIST_CAP} matching passages; other matches are not listed."
    rows = "".join(
        f"<li><span class='pill'>{_e(hit.get('source_type'))}</span> <strong>{_e(hit.get('title'))}</strong>"
        f"<small>{_file(hit)}{_where(hit.get('locator'))}</small><p style='white-space: pre-wrap'>{_e(hit.get('excerpt'))}</p></li>"  # SRC-03: the excerpt keeps its original spacing
        for hit in found.get("results", [])
    )
    note = "No model is installed, so no answer was written. These are the matching passages from your sources."
    notes = f"<p role='status'>{_e(note)}</p><p><small>{_e(shortlist)}{' ' + _e(EXCERPT_CUT) if cut else ''}</small></p>"
    return f"{notes}<ul class='results'>{rows}</ul>{_coverage(found)}"


def stop(link: Any, task_id: str) -> bool:
    """UC-009: ask the Core to stop the task at its next safe boundary (the step in progress finishes, nothing new starts)."""
    if not TASK_ID.fullmatch(task_id):
        return False
    return link is not None and link.post(f"/v1/tasks/{task_id}/cancel", {}) is not None


def _progress(record: dict[str, Any]) -> str:
    """UC-009: what the task completed and what it left undone, from the Core's checkpoint. Stated plainly, never as a guess."""
    left = progress(str(record.get("checkpoint_step") or "none"))
    done = ", ".join(_e(name).replace("_", " ") for name in left["completed"]) or "nothing"
    todo = ", ".join(_e(name).replace("_", " ") for name in left["remaining"]) or "nothing"
    return f"<p class='progress'><small>Done so far: {done}. Still to do: {todo}.</small></p>"


def block(link: Any, task_id: str, *, page: str) -> str:
    """The chat block for one task: a refresh and a stop control while it runs, then the answer, the found passages, or the reason it ended."""
    record = link.task(task_id, "") if link is not None else None
    if record is None:
        return "<p role='alert'>The Core did not answer.</p>"
    if record.get("state") not in TERMINAL:
        return (
            f"<meta http-equiv='refresh' content='{REFRESH_SECONDS};url={quote(page, safe='/?=&')}'>"
            "<p role='status'>Thinking. This page refreshes until the answer is ready.</p>"
            + _progress(record)
            + f"<form method='post' action='/chat/stop'><input type='hidden' name='task' value='{_e(task_id)}'>"
            "<button type='submit'>Stop after the current step</button></form>"
        )
    return _outcome(record) + _progress(record) + _finished(link, task_id, record)


def _outcome(record: dict[str, Any]) -> str:
    """UC-016: the canonical outcome and the next concrete step of a finished task. The Core's fields are used when it sent them; otherwise the same mapping is computed here."""
    if record.get("outcome") in OUTCOMES and record.get("next_step") in NEXT_STEP_TEXT:
        fields = {"outcome": record["outcome"], "next_step": record["next_step"]}
    else:
        fields = outcome_of(str(record.get("state")), record.get("terminal_reason"))
    return f"<p class='outcome'><small>Outcome: {_e(fields['outcome'])}. {_e(NEXT_STEP_TEXT[fields['next_step']])}</small></p>"


def _unconfirmed_link(record: dict[str, Any]) -> str:
    """R22: a question with no match may still be waiting on recognised document text; the review page is linked with the question's words."""
    objective = record.get("objective")
    words = objective.strip()[:200] if isinstance(objective, str) else ""
    href = "/attachments/review" + (f"?q={quote_plus(words)}" if words else "")
    return f"<p><small>Recognised text from scanned pages may not be confirmed yet. <a href='{href}'>Review recognised document text</a></small></p>"


def _conflicts(answer: dict[str, Any]) -> str:
    """Where the sources state different figures for one field, each figure with its source, date and excerpt, and the authority the Core gave."""
    items = answer.get("conflicts") or []
    blocks = []
    for conflict in items:
        if not isinstance(conflict, dict) or not isinstance(conflict.get("figures"), list):
            continue
        title = _e(conflict.get("field") or "a figure")
        authority = f"<p><small>Authority: {_e(conflict.get('authority'))}</small></p>" if isinstance(conflict.get("authority"), str) else ""
        rows = "".join(
            f"<li><span class='pill'>{_e(fig.get('source_type'))}</span> {_e(fig.get('exact_value'))}"
            f"{' · dated ' + _e(fig.get('dated')) if fig.get('dated') else ''}<small> {_e(fig.get('excerpt') or '')}</small></li>"
            for fig in conflict["figures"]
            if isinstance(fig, dict)
        )
        blocks.append(f"<div class='conflict'><h3>Sources disagree on {title}</h3>{authority}<ul>{rows}</ul></div>")
    return "".join(blocks)


def _model_line(answer: dict[str, Any]) -> str:
    """PRD-4-06: name the model that wrote the answer by its model ID and routing role only (the 1.1 descriptor holds nothing else)."""
    model = answer.get("model")
    if not isinstance(model, dict) or not model.get("model_id") or not model.get("role"):
        return ""
    return f"<p><small>Answered by model {_e(model['model_id'])} (role: {_e(model['role'])}).</small></p>"


def _finished(link: Any, task_id: str, record: dict[str, Any]) -> str:
    """The answer, the found passages, or the reason a finished task ended without either."""
    answer = link.task(task_id, "answer")
    if answer and answer.get("answer"):
        uncited = "" if answer.get("citations") else _unconfirmed_link(record)  # R23: no usable source may still be recognised text awaiting review
        return f"<div class='answer'><p>{_e(answer['answer'])}</p>{_model_line(answer)}{_citations(answer, task_id)}{_conflicts(answer)}{atlas_memory_web.saved_facts(link, task_id, str(answer['answer']))}{_missing(answer)}{_answer_coverage(answer)}{uncited}</div>"  # UC-L26: the coverage the answer was made under, from its own record
    found = link.task(task_id, "found")
    if found and found.get("state") in ("results", "partial"):
        return _found(found) + atlas_memory_web.saved_facts(link, task_id)
    if found and found.get("state") in ("no_results", "partial_no_results"):
        return f"<p role='status'>No matches in your sources.</p>{_coverage(found)}{_unconfirmed_link(record)}"
    return f"<p role='alert'>The question ended as {_e(record.get('state'))}: {_e(record.get('terminal_reason') or 'no answer')}.</p>"
