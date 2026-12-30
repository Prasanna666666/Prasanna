"""The home page's chat: a question goes to the Core as a task (POST /v1/tasks). The Core checks permissions, the specialists read the
owner's sources, and the local model writes a cited answer. While the task runs, a Refresh link checks again; nothing reloads by itself. If no model is installed the Core
answers with the matching passages instead, labelled as such. Everything shown is escaped."""

from __future__ import annotations

import hashlib
import html
import json
import re
import secrets
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus, urlencode

import atlas_attachment_web
import atlas_memory_web
import atlas_speech_playback_web as playback_web
from atlas_consent_web import active_sources, new_nonce
from atlas_core_link import CONSENT_PATH, DOMAIN_ASK, FILE_ASK
from atlas_query import QueryError, compile_query
from atlas_search import MAX_QUERY_CHARS, _text_units
from atlas_search import search as direct_search
from atlas_shell import WAYFINDER
from atlas_source_web import REVEAL, file_name, message_provenance

from atlas_core.document_formats import ExtractionError, TextExtractor
from atlas_core.documents import source_id_for
from atlas_core.evidence import StoredSource
from atlas_core.exact import ExactError, parse_date
from atlas_core.permission_recovery import statuses
from atlas_core.recommendation import build as build_recommendation
from atlas_core.task_outcome import NEXT_STEP_TEXT, OUTCOMES, outcome_of
from atlas_core.tasks import progress

TASK_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
SOURCES = ["documents", "mail", "photos"]  # the Core grants only what the owner allowed; anything else is refused by the Core
ALL_SOURCES = (*SOURCES, "finance", "health", "calendar", "notes")  # every source a chat question may be scoped to
DEFAULT_SOURCES = ALL_SOURCES  # chat is open on all the owner's data: each one that is not on is asked for on its own; nothing leaves this computer
TERMINAL = frozenset({"completed", "partially_completed", "failed", "cancelled", "expired"})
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
    return [source for source in ALL_SOURCES if source in allowed] or SOURCES


_ASKED: set[str] = set()  # default sources already asked in this run of the website: each is asked at most once per run
_GRANT_LOCK = threading.Lock()


def grant_defaults(link: Any) -> None:
    """Chat is open on all the owner's data (owner, 28 Dec 2026): every source that is not on is asked for, each on its own through the Core's consent
    route, so one the Core cannot offer yet (no mailbox, a restore drill not passed) does not block the others. A source the
    owner disconnected stays off until the owner turns it on again. At most once per source and run."""
    if link is None:
        return
    with _GRANT_LOCK:
        state = link.fetch(CONSENT_PATH)
        if not isinstance(state, dict):
            return
        on = active_sources(state)
        off = {row.get("source_type") for row in state.get("grants") or [] if isinstance(row, dict) and row.get("revoked") is True}  # the owner's own choice
        for source in DEFAULT_SOURCES:
            if source in on or source in off or source in _ASKED:
                continue
            _ASKED.add(source)
            if enable := getattr(link, "enable", None):  # a link that can only read cannot ask for consent
                enable(source, new_nonce())


def no_source_connected(link: Any) -> bool:
    """True only when the Core's consent state was read and no source is granted: the one case where the chat says so (the Mac's rule)."""
    if link is None:
        return False
    state = link.fetch(CONSENT_PATH)
    if not isinstance(state, dict) or statuses(state) is None:
        return False  # the Core did not return a well-formed consent state: nothing is said
    granted = {row.get("source_type") for row in state.get("grants") or [] if isinstance(row, dict) and row.get("revoked") is False}
    return not (granted & set(ALL_SOURCES))


ASK_SECONDS = 900  # a full answer from a large local model takes its time; Stop is always there, and a silent model is ended by the Core much sooner
AGENT_SECONDS = 600  # an agent run keeps its time across a restart of the Core
AGENT_PREFIX = "agent-"  # mirrors atlas_core.goal_workflow.AGENT_PREFIX


def start(link: Any, question: str, *, follow: str = "", temporary: bool = False, agent: bool = False, photo: str = "") -> str | None:
    """Submit the question as a task, continuing the conversation of `follow` when given (PRD-P04). Returns the task id, or None when the question is empty or too long, or the Core refused or did not answer."""
    text = question.strip()
    if not text:  # no length refusal in the chat: the Core decides what it accepts
        return None
    body: dict[str, Any] = {
        "objective": text,
        "source_scope": _connected(link),
        "budget": {"max_seconds": ASK_SECONDS, "max_retries": 1},
        "idempotency_key": uuid.uuid4().hex,
    }
    if TASK_ID.fullmatch(follow):
        body["follow_up_of"] = follow
    if temporary:  # PRD-P05 temporary chat: reads and saves no saved facts
        body["temporary"] = True
    if photo:  # CHAT-03: what this computer saw in the picture sent with the question, never the picture
        body["photo"] = photo
    if agent:
        body["budget"] = {"max_seconds": AGENT_SECONDS, "max_retries": 2}
        body["idempotency_key"] = f"{AGENT_PREFIX}{body['idempotency_key']}"
    reply = link.post("/v1/tasks", body) if link is not None else None
    if not (reply and reply.get("task_id")):
        return None
    task_id = str(reply["task_id"])
    with _TURNS_LOCK:  # request threads share _TURNS: eviction and insert happen together
        while len(_TURNS) >= TURNS_KEPT:
            _TURNS.pop(next(iter(_TURNS)))
        _TURNS[task_id] = (text, follow if "follow_up_of" in body else "")
    return task_id


_DRAFTS: dict[str, dict[str, Any]] = {}  # task id -> {"seq": last sequence number read, "text": the answer so far, "blocked": a source was withdrawn}
_DRAFTS_LOCK = threading.Lock()


DRAFT_WAIT = 0.12  # seconds one reading waits for more words: short, so the words flow


def draft_text(link: Any, task_id: str) -> str:
    """The answer as the Core is writing it: its partial_answer events in order. Each read starts after the last sequence number kept, so no text is
    shown twice. A source withdrawn during the answer (an error event) blocks the text for this task: nothing is shown until the final answer."""
    reader = getattr(link, "draft_events", None)
    if reader is None or not TASK_ID.fullmatch(task_id):
        return ""
    with _DRAFTS_LOCK:
        if task_id not in _DRAFTS:
            while len(_DRAFTS) >= TURNS_KEPT:
                _DRAFTS.pop(next(iter(_DRAFTS)))
        state = _DRAFTS.setdefault(task_id, {"seq": 0, "text": "", "blocked": False})
        for event in reader(task_id, state["seq"], DRAFT_WAIT):
            seq = event.get("seq")
            if type(seq) is not int or seq <= state["seq"]:
                continue
            state["seq"] = seq
            if event.get("type") == "error":
                state["blocked"], state["text"] = True, ""
            elif event.get("type") == "partial_answer" and isinstance(event.get("delta"), str) and not state["blocked"]:
                state["text"] += event["delta"]
        return "" if state["blocked"] else str(state["text"])


def forget_draft(task_id: str) -> None:
    """A finished task keeps no draft text here: the final answer is the only copy shown."""
    with _DRAFTS_LOCK:
        _DRAFTS.pop(task_id, None)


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
    message = atlas_attachment_web.message_link(evidence.get("source_id"), evidence.get("version_sha256"))
    if evidence.get("source_type") == "mail" and message:  # MAIL-03 / PRD-O04: the owner picks this message to see its attachments
        return f" · <a href='{_e(message)}'>Attachments of this message</a>"
    if evidence.get("source_type") != "documents" or not isinstance(quote, str) or not quote.strip():
        return ""
    words = quote.strip()[:200]
    return f" · <a href='/attachments/review?q={quote_plus(words)}'>Review this page</a>"


def _sender(link: Any, task_id: str, index: int, item: dict[str, Any]) -> str:
    """UC-047: for a cited message passage, the stored sender and whether the words are quoted earlier text, from the Core's passage read."""
    locator = (item.get("evidence") or {}).get("locator") or {}
    read = getattr(link, "citation", None)
    if locator.get("kind") != "message_part" or read is None:
        return ""
    detail = read(task_id, index)
    if detail is None:
        return "<br>Stored sender: not available now."
    sender, label, _ = message_provenance(detail)
    lines = ([f"Stored sender (From header): {_e(sender)}"] if sender else []) + ([_e(label)] if label else [])
    return "".join(f"<br>{line}" for line in lines)


def _document_name(link: Any, task_id: str, index: int, item: dict[str, Any]) -> str:
    """DOC-04: the cited document's real name, from the Core's owner-only reveal of exactly the cited version; the answer itself carries no name, and nothing is shown when the Core refuses."""
    evidence = item.get("evidence") or {}
    version = evidence.get("version_sha256")
    if evidence.get("source_type") != "documents" or not isinstance(version, str) or not task_id or not hasattr(link, "post"):
        return ""
    return file_name(link, task_id, index, version)


def _citations(answer: dict[str, Any], task_id: str = "", link: Any = None) -> str:
    items = answer.get("citations") or []
    if not items:
        return ""
    rows = "".join(
        f"<li><span class='quote' style='white-space: pre-wrap'>{_e(item.get('quote') or '')}</span><small>{_file(item).removesuffix(' · ') or _e(_document_name(link, task_id, index, item))}{_where((item.get('evidence') or {}).get('locator'))}{_review_link(item)}{_sender(link, task_id, index, item)}<br><a href='/source?task={_e(task_id)}&amp;n={index}'>Why / show source</a></small></li>"  # DOC-04: the quote keeps its line breaks and spacing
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
        if entry.get("state") == "partial" and searched and total is None:  # a search or listing limit was reached
            items.append(
                f"{_e(entry.get('source_type'))}: only part of it was used, because a search or listing limit was reached; "
                "other matches may exist. Ask with more specific words."
            )
            continue
        text = "fully checked" if entry.get("state") == "complete" else ("not searched" if not searched else "not finished")
        count = f"{_e(searched)} checked" if total is None else f"{_e(searched)} of {_e(total)} checked"
        items.append(f"{_e(entry.get('source_type'))}: {text} ({count})")
    return _limits(items)


def _limits(items: list[str]) -> str:
    return f"<h2>Limits</h2><ul class='limits'>{''.join(f'<li>{item}</li>' for item in items)}</ul>" if items else ""


def _passage_limit(answer: dict[str, Any]) -> str:
    """PRD-Q09: an answer that cites sources was written from a bounded set of passages, and says so."""
    if not answer.get("citations"):
        return ""
    return (
        f"<p><small>This answer was written from the best matching passages only, at most {PASSAGE_CAP} from each source in one search; "
        "other matches may exist. Ask with more specific words to reach them.</small></p>"
    )


def _missing(answer: dict[str, Any]) -> str:
    """What the answer could not use: sources not searched, withheld, or started with no result recorded, and the checks that failed."""
    items = []
    for key, text in (("not_searched", "not searched"), ("withheld_sources", "withheld"), ("search_attempted_sources", "search started, no result recorded")):
        for item in answer.get(key) or []:
            if isinstance(item, dict):
                items.append(f"{_e(item.get('source_type'))}: {text} ({_e(item.get('reason_code'))})")
    notes = _limitations(answer)
    if not (items == [] and _passed(answer)):
        items.extend(notes)
    return _limits(items)


def _passed(answer: dict[str, Any]) -> bool:
    return (answer.get("verification") or {}).get("status") == "verified"


def _limitations(answer: dict[str, Any]) -> list[str]:
    return [_e(LIMITATION_TEXT.get(code, str(code).replace("_", " "))) for code in answer.get("limitations") or []]


def _quiet_notes(answer: dict[str, Any]) -> str:
    """The limits of a passed answer with nothing missing: read on demand."""
    missing = any(answer.get(key) for key in ("not_searched", "withheld_sources", "search_attempted_sources"))
    return _limits(_limitations(answer)) if _passed(answer) and not missing else ""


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
    hits = [hit for hit in found.get("results", []) if isinstance(hit, dict)]
    return f"<ul class='results'>{''.join(_match(hit) for hit in hits[:FIRST_HITS])}</ul>" + (
        f"<details class='more-hits'><summary>{len(hits) - FIRST_HITS} more</summary><ul class='results'>{''.join(_match(hit) for hit in hits[FIRST_HITS:])}</ul></details>"
        if hits[FIRST_HITS:]
        else ""
    )


FIRST_HITS = 4
_FIELD = re.compile(r"(?m)^([a-z_]+): (.*)$")


def _match(hit: dict[str, Any]) -> str:
    """One match as a card: its kind, its name and what it says. A stored record is read as an amount or a value, never as field names."""
    fields = dict(_FIELD.findall(str(hit.get("excerpt") or "")))
    title = re.sub(r"\.(txt|md|pdf|docx?)$", "", str(hit.get("title") or ""))
    if "amount" in fields:
        said = f"{fields['amount']} {fields.get('currency', '')}".strip()
    elif "value" in fields:
        said = f"{fields['value']} {fields.get('unit', '')}".strip()
    else:
        said = "" if fields else re.sub(r"^Subject: ", "", str(hit.get("excerpt") or ""))
        said = "" if said.strip() == str(hit.get("title") or "").strip() else said
    kind = str(hit.get("source_type") or "")
    body = f"<p style='white-space: pre-wrap'>{_e(said)}</p>" if said else ""
    return f"<li><span class='pill' data-kind='{_e(kind)}'>{_e(SOURCE_WORDS.get(kind, kind))}</span><strong>{_e(title)}</strong>{body}</li>"


def _found_notes(found: dict[str, Any]) -> str:
    """PRD-Q09 / PRD-Q13: how the shortlist was made and where excerpts were cut, for the owner who opens it."""
    results = [hit for hit in found.get("results", []) if isinstance(hit, dict)]
    cut = any(
        hit.get("excerpt_cut") is True or ("excerpt_cut" not in hit and len(str(hit.get("excerpt") or "")) >= EXCERPT_LIMIT) for hit in results
    )  # the Core's flag decides when it sends one; the length is used only for a Core that does not
    shortlist = (
        f"The ranked shortlist shows up to {SHORTLIST_CAP} matching passages; other matches are not listed. "
        "Each item shows its best passage only. Use more specific words to reach others."
    )
    note = "No model is installed, so no answer was written. These are the matching passages from your sources."
    where = "".join(f"<li>{_e(hit.get('title'))}<small> {_file(hit)}{_where(hit.get('locator'))}</small></li>" for hit in results)
    return f"<p>{_e(note)}</p><p><small>{_e(shortlist)}{' ' + _e(EXCERPT_CUT) if cut else ''}</small></p><ul>{where}</ul>{_coverage(found)}"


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


STEP_NAMES = {
    "search": "Search your",
    "calendar.create": "Add a calendar entry",
    "notes.create": "Save a note",
    "calendar.send_invitation": "Send a calendar invitation",
}
STEP_NAMES.update({"desktop.click": "Click in an app", "desktop.type": "Type in an app"})  # DSK-02
STEP_STATES = {
    "planned": "waiting",
    "running": "in progress",
    "done": "done",
    "held": "waiting for your approval",
    "declined": "declined, not done",
    "expired": "approval expired, not done",
    "failed": "failed",
    "not_run": "not run",
}


def steps_block(link: Any, task_id: str, record: dict[str, Any]) -> str:
    """UC-030: the planned steps of an agent run and where each stands. Empty for an ordinary question."""
    report = link.task(task_id, "specialists")
    steps = (report or {}).get("steps")
    if not steps and not str(record.get("idempotency_key") or "").startswith(AGENT_PREFIX):
        return ""  # an ordinary question; one that asked for something to be done has steps
    if not steps and ((report or {}).get("recommendation") or {}).get("next") == "refine_goal":
        return (
            "<form method='post' action='/chat'><p role='status'><strong>One question first: what result do you want?</strong> Nothing was read or changed.</p>"
            f"<input type='hidden' name='follow' value='{_e(task_id)}'><input type='hidden' name='agent' value='1'>"
            "<p><label>The result you want<br><input name='q' size='60' maxlength='400' required></label></p><p><button type='submit'>Work through it</button></p></form>"
        )
    held = ""
    if record.get("state") not in TERMINAL:  # UC-004: the owner pauses or resumes the run at its next step
        action, label = ("resume", "Resume") if (report or {}).get("paused") else ("pause", "Pause after the current step")
        said = "<p role='status'>Paused. Nothing new starts until you resume.</p>" if action == "resume" else ""
        held = (
            f"{said}<form method='post' action='/chat/{action}'><input type='hidden' name='task' value='{_e(task_id)}'>"
            f"<button type='submit'>{label}</button></form>"
        )
    if not steps:
        return "<p><small>Steps: not planned yet or not available.</small></p>" + held
    rows = []
    for step in steps:
        name = STEP_NAMES.get(step.get("tool"), str(step.get("tool")))
        source = f" {step['source']}" if step.get("source") else ""
        state = STEP_STATES.get(step.get("state"), str(step.get("state")))
        review = " · <a href='/actions'>Review and approve</a>" if step.get("state") == "held" else ""
        undo = " · <a href='/actions'>Receipt and undo</a>" if step.get("action_id") else ""
        session = " · <a href='/desktop'>Session and results</a>" if str(step.get("tool")).startswith("desktop.") else ""
        rows.append(f"<li>{_e(name + source)}: {_e(state)}{review}{undo}{session}</li>")
    return f"<h2>Steps</h2><ol class='steps'>{''.join(rows)}</ol>{held}"


def _waiting(link: Any, task_id: str, record: dict[str, Any]) -> str:
    """UC-030: the one question a run asked before reading or planning anything, with a box for the answer and a way to stop it."""
    return (
        f"<div class='answer'>{ANSWER_MARK}<p class='reply'>{_e(record.get('question'))}</p><p><small>Nothing was read or changed.</small></p>"
        f"<form method='post' action='/chat/reply'><input type='hidden' name='task' value='{_e(task_id)}'>"
        "<p><label>Your answer<br><input name='q' maxlength='400' required></label></p><button type='submit'>Continue</button></form>"
        f"<form method='post' action='/chat/stop'><input type='hidden' name='task' value='{_e(task_id)}'>"
        "<button type='submit'>Stop this request</button></form></div>"
    )


def reply(link: Any, task_id: str, answer: str) -> bool:
    """UC-030: the owner's answer to a waiting run's one question, over the signed link."""
    if link is None or not TASK_ID.fullmatch(task_id):
        return False
    return link.post(f"/v1/agent-runs/{task_id}/reply", {"answer": answer}) is not None


def refresh_link(href: str) -> str:
    """A visible Refresh link. The page never reloads by itself, so typed input is never lost."""
    return f"<p><a href='{_e(href)}'>Refresh</a></p>"


LIVE_SCRIPT = r"""(function(){
var box=document.getElementById('answer-live');if(!box)return;
var gen=window.__liveGen=(window.__liveGen||0)+1,task=box.getAttribute('data-task'),since=Date.now();
var calm=matchMedia('(prefers-reduced-motion: reduce)').matches,full='',shown=0,done=false;
/* The same paragraphs, lists and bold words while they arrive as when they are done. Escaped first. */
function words(t){
  var esc=t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\*\*(?=\S)(.+?)\*\*/g,'<strong>$1</strong>').replace(/\*\*/g,'');
  if((t.match(/^\s*(?:[-*•] |\d{1,2}[.)] )/gm)||[]).length<2&&!/^#/m.test(t))return esc;
  var kind='',out='';esc.split('\n').forEach(function(l){
    var b=/^\s*[-*•] +(.+)/.exec(l),n=b?null:/^\s*\d{1,2}[.)] +(.+)/.exec(l),now=b?'ul':n?'ol':'';
    if(now!==kind){out+=(kind?'</'+kind+'>':'')+(now?'<'+now+'>':'');kind=now;}
    var s=(b||n||[0,l.replace(/^#+ */,'')])[1];if(s.trim())out+=now?'<li>'+s+'</li>':'<p>'+s+'</p>';});
  return out+(kind?'</'+kind+'>':'');
}
function near(){return document.documentElement.scrollHeight-innerHeight-scrollY<160;}
function mine(){return window.__liveGen===gen&&document.getElementById('answer-live')===box;}
/* The words the Core has so far are let out at a steady pace: faster when more are waiting, so the text flows and never jumps. */
function flow(){
  if(!mine())return;
  if(shown<full.length){
    var follow=near(),step=calm?full.length:Math.max(2,Math.ceil((full.length-shown)/22));shown=Math.min(full.length,shown+step);
    var el=box.querySelector('.stream');if(!el){el=document.createElement('div');el.className='reply stream';box.querySelector('.answer').append(el);}
    el.innerHTML=words(full.slice(0,shown));if(follow)scrollTo(0,document.documentElement.scrollHeight);
  }else if(done){return window.atlasSwap?window.atlasSwap('/home?task='+task,true):void(location.href='/home?task='+task);}
  requestAnimationFrame(function(){setTimeout(flow,26);});
}
function tick(){
  if(!mine())return;
  fetch('/chat/live?task='+task,{credentials:'same-origin',cache:'no-store'}).then(function(r){if(!r.ok)throw 0;return r.json();}).then(function(j){
    if(!mine())return;
    if(j.text.length>=full.length)full=j.text;
    var now=box.querySelector('.now');if(now&&j.now&&now.textContent!==j.now)now.textContent=j.now;
    var trail=box.querySelector('.trail');if(trail&&j.trail&&trail.dataset.was!==j.trail){trail.dataset.was=j.trail;trail.innerHTML=j.trail;}
    if(j.done){done=true;return;}
    setTimeout(tick,Date.now()-since<60000?180:900);
  }).catch(function(){setTimeout(tick,2500);});
}
tick();flow();
})();"""


SOURCE_WORDS = {
    "documents": "documents",
    "finance": "finance",
    "health": "health",
    "travel": "trips",
    "photos": "photos",
    "mail": "mail",
    "calendar": "calendar",
    "notes": "notes",
    "energy": "energy",
}


def _sources_said(kinds: list[str]) -> str:
    """Up to three sources in plain words: "documents, finance and trips"."""
    names = list(dict.fromkeys(SOURCE_WORDS.get(kind, kind.replace("_", " ")) for kind in kinds if kind))
    if len(names) > 3:  # noqa: PLR2004 - three names are read at a glance
        names = [*names[:2], f"{len(names) - 2} more"]
    return " and ".join(([", ".join(names[:-1])] if names[1:] else []) + names[-1:])


def now_line(steps: list[dict[str, Any]]) -> str:
    """What Atlas is doing at this moment: the latest recorded step that is not finished."""
    doing = [step for step in steps if not step.get("done")]
    searches = [step for step in doing if step.get("kind") == "search"]
    if len(searches) > 1:  # several sources are searched together with the same words
        return f"Searching {_sources_said([str(step.get('source_type')) for step in searches])} for “{searches[0].get('query')}”"
    return step_words(doing[0]) if doing else "Thinking"


def live(link: Any, task_id: str) -> dict[str, Any] | None:
    """One small reading of a running task for the open chat: the line of what is happening, the answer text so far, and whether it is finished."""
    record = link.task(task_id, "") if link is not None and TASK_ID.fullmatch(task_id) else None
    if record is None:
        return None
    waiting = record.get("state") == "waiting_for_owner"
    if record.get("state") in TERMINAL or waiting:
        answer = {} if waiting else link.task(task_id, "answer") or {}
        return {"done": True, "now": "", "text": str(answer.get("answer") or "")}
    steps = _work(link, task_id)
    return {"done": False, "now": now_line(steps), "trail": _trail(steps), "text": draft_text(link, task_id)}


def block(link: Any, task_id: str, *, page: str, playback: Any = None) -> str:
    """The chat block for one task: a refresh link and a stop control while it runs, then the answer, the found passages, or the reason it ended."""
    record = link.task(task_id, "") if link is not None else None
    if record is None:
        state = getattr(link, "connection", None)
        if state == "reconnecting":
            return (
                refresh_link(quote(page, safe="/?=&"))
                + "<p role='status'>Reconnecting to the Core. Nothing is sent again; use Refresh to check the same task.</p>"
            )
        said = "Disconnected from the Core. " if state == "disconnected" else ""
        return f"<p role='alert'>{said}The Core did not answer.</p>"
    asked, earlier = _asked(task_id, record), _earlier(link, task_id, playback)
    if record.get("state") == "waiting_for_owner":
        return earlier + asked + _waiting(link, task_id, record)
    if record.get("state") not in TERMINAL:
        steps = steps_block(link, task_id, record)  # only an agent run has planned steps
        return (
            f"{earlier}{asked}<div id='answer-live' data-state='running' data-task='{_e(task_id)}'>"
            f"<div class='answer draft'>{ANSWER_MARK}<details class='searched'><summary class='now' role='status'>Thinking</summary><ol class='trail'></ol></details></div>{steps}"
            f"<form method='post' action='/chat/stop' hidden><input type='hidden' name='task' value='{_e(task_id)}'>"
            f"<button type='submit'>Stop</button></form></div><script>{LIVE_SCRIPT}</script>"
        )
    forget_draft(task_id)
    how = _outcome(record) + _progress(record)  # how the task went is inside the closed line above the reply, whatever state it ended in
    return earlier + asked + _finished(link, task_id, record, how, playback) + steps_block(link, task_id, record)


def asked_words(task_id: str, record: dict[str, Any]) -> str:
    """The words a task was asked, from the Core or, until it sends them, from this run of the website."""
    words = record.get("objective") or _TURNS.get(task_id, ("", ""))[0]
    return words if isinstance(words, str) else ""


ANSWER_MARK = f"<svg class='amark' viewBox='0 0 100 100' aria-hidden='true' focusable='false'>{WAYFINDER}</svg>"  # the Atlas mark beside an answer


def _asked(task_id: str, record: dict[str, Any]) -> str:
    """The owner's own question, shown as their side of the conversation."""
    words = asked_words(task_id, record)
    return f"<p class='bubble you'>{_e(words)}</p>" if words.strip() else ""


_TURNS: dict[str, tuple[str, str]] = {}  # task -> (question, the task it followed); memory only, gone on restart, never logged
_TURNS_LOCK = threading.Lock()
THREAD_TURNS = 20
TURNS_KEPT = 200

_BULLET, _NUMBERED = re.compile(r"\s*[-*•] +(.+)"), re.compile(r"\s*\d{1,2}[.)] +(.+)")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")


def worded(text: Any) -> str:
    """The model's words as they were meant to read: its paragraphs, lists and bold words. Everything is escaped first, so nothing in an answer is ever markup of its own."""
    text = str(text)
    lines = [line.rstrip() for line in text.strip().splitlines()]
    listed = sum(bool(_BULLET.fullmatch(line) or _NUMBERED.fullmatch(line)) for line in lines) > 1  # one line alone is not a list
    if not _BOLD.search(text) and not listed and not any(line.startswith("#") for line in lines):
        return f"<p class='reply'>{_e(text)}</p>"
    out: list[str] = []
    kind = ""
    for line in lines:
        bullet, numbered = (_BULLET.fullmatch(line), _NUMBERED.fullmatch(line)) if listed else (None, None)
        now = "ul" if bullet else "ol" if numbered else ""
        if now != kind:
            out.append((f"</{kind}>" if kind else "") + (f"<{now}>" if now else ""))
            kind = now
        found = bullet or numbered
        said = _BOLD.sub(r"<strong>\1</strong>", _e(found.group(1) if found else line.lstrip("# ")))
        if said:
            out.append(f"<li>{said}</li>" if now else f"<p><strong>{said}</strong></p>" if line.startswith("#") else f"<p>{said}</p>")
    if kind:
        out.append(f"</{kind}>")
    return f"<div class='reply rich'>{''.join(out)}</div>"


def _earlier(link: Any, task_id: str, playback: Any = None) -> str:
    """The turns before this one, oldest first. Each is read from the Core again, so a deleted question is not shown."""
    turns: list[str] = []
    previous = _TURNS.get(task_id, ("", ""))[1]
    while previous and len(turns) < THREAD_TURNS:
        record = link.task(previous, "")
        if record is None:
            break
        answer = link.task(previous, "answer") or {}
        said = worded(answer["answer"]) if answer.get("answer") else "<p class='reply'>No answer was given.</p>"
        link_to = f"<small><a href='/home?task={_e(previous)}'>Sources</a></small>"
        hear = playback_web.answer_control(playback, previous, answer)  # UC-060: an earlier verified answer can be heard too
        turns.append(f"{_asked(previous, record)}<div class='answer'>{ANSWER_MARK}{said}{link_to}{hear}</div>")
        previous = _TURNS.get(previous, ("", ""))[1]
    return "".join(reversed(turns))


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
    groups_left_out = answer.get("more_groups")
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
        more = conflict.get("more_figures")
        cut = f"<p><small>{_e(more)} more differing figures are not listed here. Open the sources above to read them.</small></p>" if more else ""
        blocks.append(f"<div class='conflict'><h3>Sources disagree on {title}</h3>{authority}<ul>{rows}</ul>{cut}</div>")
    if groups_left_out:
        blocks.append(
            f"<p role='status'>{_e(groups_left_out)} more disagreements are not listed, to keep this answer readable. Ask about one item to see its figures.</p>"
        )
    return "".join(blocks)


def _model_line(answer: dict[str, Any]) -> str:
    """PRD-4-06: name the model that wrote the answer by its model ID and routing role only (the 1.1 descriptor holds nothing else)."""
    model = answer.get("model")
    if not isinstance(model, dict) or not model.get("model_id") or not model.get("role"):
        return ""
    return f"<p><small>Answered by model {_e(model['model_id'])} (role: {_e(model['role'])}).</small></p>"


def _answer_facts(link: Any, task_id: str, answer: dict[str, Any]) -> str:
    """PRD-P05: the saved-facts panel beside an answer. An answer without a used context is shown as before, with no version claim."""
    used = answer.get("used_context")
    facts = used.get("facts") if isinstance(used, dict) else None
    if isinstance(facts, list):
        return atlas_memory_web.saved_facts_for_answer(link, task_id, str(answer["answer"]), facts)
    return atlas_memory_web.saved_facts(link, task_id)


def _why_used(link: Any, answer: dict[str, Any]) -> str:
    """PRD-P05 "why used": the saved facts and earlier turns the Core gave the local model. Each fact is looked up by its id and shown as the version the answer used."""
    used = answer.get("used_context")
    if not isinstance(used, dict):
        return ""
    facts, turns = used.get("facts") or [], used.get("turns") or []
    if not facts and not turns:
        return ""
    rows = atlas_memory_web.used_fact_rows(link, facts)
    rows += [f"<li><a href='/home?task={_e(turn)}'>Earlier question {number}</a> in this conversation</li>" for number, turn in enumerate(turns, 1)]
    return f"<details><summary>Why used: given to the local model</summary><ul>{''.join(rows)}</ul><p><a href='/memory'>Review or correct saved facts</a></p></details>"


def _count(value: Any, unit: str = "") -> str:
    return f"{_e(value)}{unit}" if type(value) in (int, float) else "unavailable"


def _details_block(rows: list[tuple[str, str]], extra: str = "") -> str:
    """One collapsed block under a reply. Values are already escaped."""
    body = "".join(f"<dt>{name}</dt><dd>{value}</dd>" for name, value in rows)
    return f"<details class='activity'><summary>Details</summary><dl>{body}</dl>{extra}</details>"


def _not_searched(record: Mapping[str, Any], skipped: list[str]) -> str:
    scope = record.get("source_scope") or []
    skipped = skipped + [f"{name} (not part of this question)" for kind, name in SOURCE_NAMES.items() if scope and kind not in scope]
    return "; ".join([*skipped, "the public web"])


_ONE_DAY = 24 * 60 * 60


def _total_duration(record: Mapping[str, Any]) -> str:
    """PRD-4-06: the whole task's wall time as the Core's clock recorded it (question accepted to last update), or unavailable when the record lacks it."""
    try:
        start = datetime.fromisoformat(str(record["created_at"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(record["updated_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return "unavailable"
    seconds = (end - start).total_seconds()
    return f"{seconds:.1f} s" if 0 <= seconds < _ONE_DAY and record.get("state") == "completed" else "unavailable"


def _answer_duration(activity: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    """The span the Core measured for this answer (a file question has no task record), else the task record's, else unavailable. Never estimated."""
    measured = activity.get("total_ms")
    if type(measured) is int and 0 <= measured <= _ONE_DAY * 1000:
        return f"{measured / 1000:.1f} s"
    return _total_duration(record)


def _details(answer: dict[str, Any], record: Mapping[str, Any], extra: str = "") -> str:
    """The model that ran, the numbers the runtime reported, and what was and was not searched. Counts only: no prompt, query or model reasoning."""
    activity = answer.get("activity")
    if not isinstance(activity, dict):
        return _details_block([("Activity", "No record is available for this answer.")], extra)
    model = answer.get("model")
    called = bool(activity.get("model_calls"))
    if not called:
        name, ran = "none", "No model was called. Atlas wrote a fixed statement."
    else:
        ran = "A local model wrote this answer. No cloud model was used."
        name = "not reported"
        if isinstance(model, dict):
            reason = model.get("route_reason")
            why = f", {_e(str(reason).replace('_', ' '))}" if reason else ""
            name = f"{_e(model.get('model_id'))} (role: {_e(model.get('role'))}, runtime: {_e(model.get('runtime'))}{why})"
    shown = model.get("version") if isinstance(model, dict) else None
    version = _e(shown) if shown else "not reported: the answer's model record holds no version"  # PRD-4-06: said, not invented
    selection = activity.get("model_selection")
    if not called:
        chosen = "none"
    elif selection == "owner":  # PRD-4-06: the model the owner picked, named apart from the model that ran
        chosen = f"{_e(activity.get('selected_model') or 'not reported')}: You chose this model"
    elif selection == "auto":
        chosen = "Auto: Atlas chose this model"
    else:
        chosen = "not reported"
    rows = [
        ("Selected model", chosen),
        ("Effective model", name),
        ("Model version", version if called else "none"),
        ("Local execution", ran),
        ("Answer-writing model calls", _count(activity.get("model_calls"))),
        ("Input tokens", _count(activity.get("input_tokens"))),
        ("Output tokens", _count(activity.get("output_tokens"))),
        ("Time to first token", _count(activity.get("first_token_ms"), " ms")),
        ("Total duration", _answer_duration(activity, record)),
        ("Model generation time", _count(activity.get("generation_ms"), " ms")),
        ("Generation speed", _count(activity.get("tokens_per_second"), " tokens per second")),
    ]
    checked = {e.get("source_type"): e for e in (answer.get("coverage") or {}).get("sources") or []}
    searched = []
    for entry in activity.get("sources") or []:
        total = checked.get(entry.get("source_type"), {})
        of = "" if total.get("total") is None else f" of {_e(total['total'])}"
        items = f", {_e(total.get('searched'))}{of} items checked" if total else ""
        found = f"{_e(entry.get('passages'))} passages retrieved"
        if entry.get("sections") is not None:  # PRD-4-06: an attached file says how much of it was searched and how much the model was given
            found = f"{_e(entry['sections'])} sections searched, {_e(entry.get('passages'))} given to the model"
        searched.append(f"{_e(entry.get('source_type'))}: {found}, {_e(entry.get('cited'))} cited{items}")
    rows.append(("Tool and search evidence", "; ".join(searched) or "no source record is available"))  # counts per permitted source, never the query words
    rows.append(("Extra searches the model asked for", _count(activity.get("model_searches"))))
    failed = sum(item.get("count", 0) for item in (answer.get("coverage") or {}).get("failed") or [])
    rows.append(("Items that could not be read", _count(failed)))
    skipped = [f"{_e(item.get('source_type'))} ({_e(item.get('reason_code'))})" for item in answer.get("not_searched") or [] if isinstance(item, dict)]
    rows.append(("Not searched", _not_searched(record, skipped)))
    return _details_block(rows, extra)


def _found_details(found: dict[str, Any], record: Mapping[str, Any]) -> str:
    """Details of a reply with no written answer: what was searched without a model."""
    searched = [
        f"{_e(e.get('source_type'))}: {_e(e.get('searched'))} of {_e(e.get('total'))} items checked" for e in found.get("coverage") or [] if isinstance(e, dict)
    ]
    return _details_block(
        [
            ("Model used", "none: no local model wrote a reply"),
            ("Tokens and timings", "unavailable"),
            ("Matches shown", _count(len(found.get("results") or []))),
            ("Searched", "; ".join(searched) or "no source record is available"),
            ("Not searched", _not_searched(record, [])),
        ]
    )


def step_words(step: dict[str, Any]) -> str:
    """One recorded step in plain words, with what it really searched, found or read."""
    kind, done = step.get("kind"), bool(step.get("done"))
    source = SOURCE_WORDS.get(str(step.get("source_type")), str(step.get("source_type") or "").replace("_", " "))
    if kind == "search":
        found = step.get("found")
        result = "" if not isinstance(found, int) else (f" · {found} found" if found else " · nothing")
        return f"{'Searched' if done else 'Searching'} {source} for “{step.get('query')}”{result}"
    if kind == "read":
        return f"{'Read' if done else 'Reading'} {re.sub(r'[.](txt|md|pdf|docx?)$', '', str(step.get('title')))}"
    if kind == "think":
        return f"{'Worked' if done else 'Working'} out what {source} says"
    if kind == "write":
        return "Wrote the answer" if done else "Writing the answer"
    return "Checked it against your sources" if done else "Checking it against your sources"


def _work(link: Any, task_id: str) -> list[dict[str, Any]]:
    """The steps the Core recorded for this question; none when it cannot say."""
    reply = link.task(task_id, "work") if link is not None else None
    steps = (reply or {}).get("steps")
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def _trail(steps: list[dict[str, Any]]) -> str:
    rows = ((_e(step.get("source_type") or step.get("kind")), "" if step.get("done") else " class='doing'", _e(step_words(step))) for step in steps)
    return "".join(f"<li data-kind='{kind}'{doing}>{words}</li>" for kind, doing, words in rows)


def _made(link: Any, task_id: str, kinds: list[str], inside: str) -> str:
    """The one closed line above an answer. Opened, it shows each step Atlas really took, and below them the full record."""
    steps = _work(link, task_id)
    read = sum(1 for step in steps if step.get("kind") == "read")
    said = _sources_said([str(s.get("source_type")) for s in steps if s.get("kind") == "search" and s.get("found")] or kinds)
    line = f"Read {read} item{'' if read == 1 else 's'} in {said}" if read and said else f"Looked in {said}" if said else "How I looked"
    trail = f"<ol class='trail'>{_trail(steps)}</ol>" if steps else ""
    return f"<details class='searched'><summary>{_e(line)}</summary><div class='made'>{trail}<details class='record'><summary>Full record</summary>{inside}</details></div></details>"


def _source_chips(answer: dict[str, Any], task_id: str, link: Any) -> str:
    """The cited sources as small chips; a tap shows the exact words that were used."""
    named: dict[tuple[str, str], str] = {}  # one chip per source, with every passage used from it inside
    for index, item in enumerate(answer.get("citations") or []):
        if not isinstance(item, dict):
            continue
        evidence = item.get("evidence") or {}
        kind = str(evidence.get("source_type") or "source")
        name = _file(item).removesuffix(" · ") or _e(_document_name(link, task_id, index, item)) or _e(SOURCE_WORDS.get(kind, kind).capitalize())
        key = (kind, re.sub(r"\.(txt|md|pdf|docx?)$", "", name))
        named[key] = named.get(key, "") + (
            f"<blockquote><span class='quote' style='white-space: pre-wrap'>{_e(item.get('quote') or '')}</span>"
            f"<small>{_where(evidence.get('locator'))} · <a href='/source?task={_e(task_id)}&amp;n={index}'>Open</a>{_review_link(item)}{_sender(link, task_id, index, item)}</small></blockquote>"
        )
    chips = "".join(
        f"<li><details name='source'><summary data-kind='{_e(kind)}'>{name}</summary>{quotes}</details></li>" for (kind, name), quotes in named.items()
    )
    return f"<ol class='chips citations' aria-label='Sources'>{chips}</ol>" if chips else ""


def learning_strategy(answer: Mapping[str, Any]) -> str:
    """A bounded strategy label derived from the actual answer route, never from task content."""
    model = answer.get("model")
    raw = model.get("model_id") if isinstance(model, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        return "passages"
    label = re.sub(r"[^a-z0-9_.-]+", "-", raw.casefold()).strip("-.")
    if not label or not label[0].isalpha():
        return "model-" + label[:42]
    return label[:48]


def learning_feedback_block(task_id: str, answer: Mapping[str, Any], temporary: bool = False) -> str:
    """Small explicit owner feedback controls; only bounded route labels are submitted."""
    if temporary or not TASK_ID.fullmatch(task_id):
        return ""
    strategy = learning_strategy(answer)
    return (
        "<form class='learning-feedback' method='post' action='/chat/feedback'>"
        f"<input type='hidden' name='task' value='{_e(task_id)}'>"
        f"<input type='hidden' name='strategy' value='{_e(strategy)}'>"
        "<small>Was this answer useful?</small> "
        "<button name='signal' value='helpful' type='submit'>Helpful</button> "
        "<button name='signal' value='unhelpful' type='submit'>Not helpful</button> "
        "<button name='signal' value='corrected' type='submit'>Needs correction</button>"
        "</form>"
    )


def submit_learning_feedback(link: Any, form: Mapping[str, str]) -> bool:
    """Send only workflow, actual answer route and an explicit signal to the encrypted learning ledger."""
    task_id, strategy, signal = str(form.get("task", "")), str(form.get("strategy", "")), str(form.get("signal", ""))
    if link is None or not TASK_ID.fullmatch(task_id) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,47}", strategy):
        return False
    if signal not in ("helpful", "unhelpful", "corrected"):
        return False
    record = link.task(task_id, "")
    answer = link.task(task_id, "answer") if record and record.get("state") in TERMINAL else None
    if not record or record.get("temporary") or not isinstance(answer, dict) or learning_strategy(answer) != strategy:
        return False
    return link.post("/v1/learning/feedback", {"workflow": "chat", "strategy": strategy, "signal": signal}) is not None


def learning_insight_block(link: Any, task_id: str = "") -> str:
    """Show a conservative, evidence-backed recommendation and an explicit owner approval action."""
    if link is None or not callable(getattr(link, "fetch", None)):
        return ""
    result = link.fetch("/v1/learning/recommendation?workflow=chat")
    recommendation = result.get("recommendation") if isinstance(result, dict) else None
    if not isinstance(recommendation, dict) or not recommendation.get("advisory_only"):
        return ""
    strategy = recommendation.get("recommended_strategy")
    compared = recommendation.get("compared_with")
    observations = recommendation.get("observations")
    confidence = recommendation.get("confidence_floor")
    if not isinstance(strategy, str) or not isinstance(compared, str) or type(observations) is not int:
        return ""
    confidence_text = f"{confidence * 100:.0f}%" if isinstance(confidence, (int, float)) else "not established"
    approval = ""
    if TASK_ID.fullmatch(task_id) and strategy != "passages":
        models = link.fetch("/v1/model-choice")
        eligible = models.get("eligible") if isinstance(models, dict) else None
        if isinstance(eligible, list) and any(isinstance(item, dict) and item.get("model_id") == strategy for item in eligible):
            approval = (
                "<form method='post' action='/chat/learning/apply'>"
                f"<input type='hidden' name='task' value='{_e(task_id)}'>"
                f"<input type='hidden' name='strategy' value='{_e(strategy)}'>"
                "<button type='submit'>Use this model</button></form>"
            )
    return (
        "<section class='learning-insight'><h2>What Atlas is learning</h2>"
        f"<p>Current evidence favours <strong>{_e(strategy)}</strong> over {_e(compared)} "
        f"({observations} observations; conservative confidence floor {confidence_text}).</p>"
        f"{approval}"
        "<p><small>This is not an automatic change: the recommendation is applied only if you approve it. Atlas never changes permissions or code by itself.</small></p></section>"
    )


def apply_learning_recommendation(link: Any, form: Mapping[str, str]) -> bool:
    """Re-read the current recommendation and eligible local models before an owner-approved model choice."""
    task_id, strategy = str(form.get("task", "")), str(form.get("strategy", ""))
    if link is None or not TASK_ID.fullmatch(task_id) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,47}", strategy):
        return False
    recommendation = link.fetch("/v1/learning/recommendation?workflow=chat")
    proposed = recommendation.get("recommendation") if isinstance(recommendation, dict) else None
    models = link.fetch("/v1/model-choice")
    eligible = models.get("eligible") if isinstance(models, dict) else None
    if not isinstance(proposed, dict) or proposed.get("recommended_strategy") != strategy or not proposed.get("requires_owner_approval"):
        return False
    if not isinstance(eligible, list) or not any(isinstance(item, dict) and item.get("model_id") == strategy for item in eligible):
        return False
    return link.post("/v1/model-choice", {"choice": strategy}) is not None


def _finished(link: Any, task_id: str, record: dict[str, Any], how: str = "", playback: Any = None) -> str:
    """The answer, the found passages, or the reason a finished task ended without either."""
    answer = link.task(task_id, "answer")
    if answer and answer.get("answer"):
        words = worded(answer["answer"])
        uncited = "" if answer.get("citations") else _unconfirmed_link(record)  # R23: no usable source may still be recognised text awaiting review
        after = "" if record.get("temporary") else atlas_memory_web.feedback_form(task_id)  # UC-059: a temporary chat offers nothing that saves
        about = f"{_model_line(answer)}{_why_used(link, answer)}{_answer_coverage(answer)}{_passage_limit(answer)}{_quiet_notes(answer)}{how}"  # UC-L26: coverage from the answer's own record
        hear = playback_web.answer_control(playback, task_id, answer) if playback is not None and playback.available else ""  # UC-060
        kinds = [str((item.get("evidence") or {}).get("source_type") or "") for item in answer.get("citations") or [] if isinstance(item, dict)]
        searched = [str(row.get("source_type")) for row in (answer.get("coverage") or {}).get("sources") or [] if isinstance(row, dict) and row.get("searched")]
        # The answer reads as an answer. How it was made is one closed line above it; the sources are small chips below it.
        made = _made(
            link, task_id, searched or kinds, f"{_missing(answer)}{uncited}{_details(answer, record, about)}{_answer_facts(link, task_id, answer)}{after}"
        )
        return (
            f"<div class='answer'>{ANSWER_MARK}{made}{words}{_conflicts(answer)}{_source_chips(answer, task_id, link)}{hear}{learning_feedback_block(task_id, answer, bool(record.get('temporary')))}</div>"
            + learning_insight_block(link, task_id)
        )
    found = link.task(task_id, "found")
    if found and found.get("state") in ("results", "partial"):
        kinds = [str(hit.get("source_type")) for hit in found.get("results", []) if isinstance(hit, dict)]
        made = _made(link, task_id, kinds, f"{_found_notes(found)}{atlas_memory_web.saved_facts(link, task_id)}{_found_details(found, record)}{how}")
        models = link.fetch("/v1/model-choice") if callable(getattr(link, "fetch", None)) else None
        ready = bool(isinstance(models, dict) and models.get("eligible"))
        why = (
            "I was busy and could not write an answer just now. This is what I found; ask again for more."
            if ready
            else "Here is what I found. Add a model in Settings and I can answer in words."
        )
        return f"<div class='answer'>{ANSWER_MARK}{made}<p class='reply' role='status'>{why}</p>{_found(found)}</div>"
    if found and found.get("state") in ("no_results", "partial_no_results"):
        partly = "<p>The search was not complete, so more may exist.</p>" if found.get("state") == "partial_no_results" else ""
        made = _made(link, task_id, [], f"{partly}{_coverage(found)}{_unconfirmed_link(record)}{_found_details(found, record)}{how}")
        return f"<div class='answer'>{ANSWER_MARK}{made}<p class='reply' role='status'>I found nothing about that in your sources.</p></div>"
    why = "I stopped there." if record.get("state") == "cancelled" else "I could not finish that one. Try again."
    ended = f"<p>The question ended as {_e(record.get('state'))}: {_e(record.get('terminal_reason') or 'no answer')}.</p>"
    return f"<div class='answer'>{ANSWER_MARK}{_made(link, task_id, [], ended + how)}<p class='reply' role='alert'>{why}</p></div>"


# ---- PRD-P09: one supported recommendation from a finished answer: an invoice due date -------------------------------------------------------
_DUE = re.compile(r"\b(?:due|payable|pay by)\b[^\n.]{0,40}?\b([0-9]{4}-[0-9]{2}-[0-9]{2})\b", re.IGNORECASE)
RECHECKABLE = frozenset({".txt", ".md"})  # text the site can read exactly as the Core did, without a parser


class _CitedSources:
    """The builder's source store: the current text of cited documents, read from the owner's folder. A changed file no longer matches."""

    def __init__(self) -> None:
        self.sources: dict[str, StoredSource] = {}

    def get(self, source_id: str) -> StoredSource | None:
        return self.sources.get(source_id)


def _is_cited_text_file(root: Path, path: Path, wanted: str) -> bool:
    """Whether `path` is the cited text file: below the folder, named by the cited source id, a text type, and reached through no link."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    return (
        source_id_for(relative.as_posix()) == wanted
        and path.suffix.lower() in RECHECKABLE
        and not any(part.startswith(".") for part in relative.parts)
        and path.is_file()
        and path.resolve() == root / relative
    )


def _document_source(link: Any, folder: Path, task_id: str, index: int, evidence: Mapping[str, Any]) -> tuple[StoredSource, str] | None:
    """The cited file as a stored source, with its name; None unless it is a text file in the folder, reached through no link. The Core gives the
    recorded path of the cited version (it checks the version is current); the file is not searched for."""
    wanted = str(evidence.get("source_id"))
    found = link.post(REVEAL, {"task_id": task_id, "citation_index": index, "expected_version": str(evidence.get("version_sha256"))})
    path = Path(str(found["path"])) if found and found.get("path") else None
    if path is None or not _is_cited_text_file(Path(folder).resolve(), path, wanted):
        return None
    try:
        read = TextExtractor().extract(path.read_bytes())
    except (ExtractionError, OSError):
        return None
    return StoredSource(wanted, str(evidence.get("source_type")), read.text, blocks=read.blocks), path.name


def _due_line(source: StoredSource, evidence: Mapping[str, Any]) -> tuple[dict[str, Any], str] | None:
    """The whole line holding the cited span, as a citation, with the due date it states; None when it states none."""
    start, end = evidence["span"]["start"], evidence["span"]["end"]
    low = source.text.rfind("\n", 0, start) + 1
    high = source.text.find("\n", end)
    high = len(source.text) if high < 0 else high
    found = _DUE.search(source.text[low:high])
    if found is None:
        return None
    try:
        parse_date(found.group(1))
    except ExactError:
        return None
    line = {**evidence, "locator": {"kind": "span_only"}, "span": {"start": low, "end": high}}
    return {"evidence": line, "quote": source.text[low:high]}, found.group(1)


def recommendation_for(link: Any, folder: Path | None, task_id: str) -> dict[str, Any] | None:
    """PRD-P09: what to do about an invoice due date in a finished answer, built by `recommendation.build`. A recommendation only when a
    cited passage states the date and checks against the file now; an answer that states a due date without that is an unsupported
    suggestion. None when the question and answer are not about an invoice due date. Nothing is performed."""
    record = link.task(task_id, "") if link is not None else None
    answer = link.task(task_id, "answer") if record is not None else None
    if record is None or not answer or not answer.get("answer") or "invoice" not in f"{record.get('objective')} {answer['answer']}".casefold():
        return None
    store, supported = _CitedSources(), []
    for index in range(len(answer.get("citations") or [])):
        passage: dict[str, Any] | None = link.citation(task_id, index)
        if passage is None or folder is None:
            continue
        read = _document_source(link, folder, task_id, index, passage["evidence"])
        if read is None or read[0].version_sha256 != passage["evidence"]["version_sha256"]:
            continue
        line = _due_line(read[0], passage["evidence"])
        if line is not None:
            store.sources[read[0].source_id] = read[0]
            supported.append((line[1], line[0], read[1], index, str((passage.get("why") or {}).get("summary") or "")))
    dates = {item[0] for item in supported}
    if len(dates) != 1:
        stated = _DUE.search(str(answer["answer"]))
        if dates:
            text = "The sources state different due dates; check them before paying."
        elif stated is not None:
            text = f"Check the due date {stated.group(1)} before acting on it."
        else:
            return None
        return {**build_recommendation(text, [], store), "passages": []}
    due, _, name, _, _ = supported[0]
    action = {
        "action": "calendar.create",
        "payload": {
            "id": "due-" + hashlib.sha256(f"{task_id}:{due}".encode()).hexdigest()[:32],
            "title": f"Invoice due: {name}"[:100],
            "date": due + "T09:00:00+00:00",
            "fields": {"starts": due + "T09:00:00+00:00", "ends": due + "T09:30:00+00:00", "starts_zone": "Etc/UTC", "ends_zone": "Etc/UTC"},
        },
    }
    out = build_recommendation(f"Pay or check this invoice by {due}.", [item[1] for item in supported], store, suggested_action=action)
    out["passages"] = [{"quote": item[1]["quote"], "file": item[2], "index": item[3], "why": item[4]} for item in supported]
    return out


def _proposal_digest(proposal: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(proposal["action"], sort_keys=True).encode()).hexdigest()


def recommendation_block(link: Any, folder: Path | None, task_id: str) -> str:
    found = recommendation_for(link, folder, task_id)
    if found is None:
        return ""
    if found["kind"] != "recommendation":
        return (
            f"<section role='status'><h2>Unsupported suggestion</h2><p>{_e(found['text'])}</p>"
            "<p><strong>Not a recommendation:</strong> no single checked source passage supports it, so no action is offered.</p></section>"
        )
    passages = "".join(
        f"<li><span class='quote' style='white-space: pre-wrap'>{_e(p['quote'])}</span><small>{_e(p['file'])}. Why: {_e(p['why'])} "
        f"Atlas checked this passage against the file as it is now. <a href='/source?task={_e(task_id)}&amp;n={p['index']}'>Why / show source</a></small></li>"
        for p in found["passages"]
    )
    proposal = found["proposal"]
    payload = proposal["action"]["payload"]
    return (
        f"<section><h2>Recommendation</h2><p>{_e(found['text'])}</p><ol class='citations'>{passages}</ol>"
        f"<p><strong>Proposal only:</strong> add the calendar event &ldquo;{_e(payload['title'])}&rdquo;, {_e(payload['fields']['starts'])} to "
        f"{_e(payload['fields']['ends'])}. Nothing is done unless you press the button.</p>"
        f"<form method='post' action='/recommendation/act'><input type='hidden' name='task' value='{_e(task_id)}'>"
        f"<input type='hidden' name='digest' value='{_proposal_digest(proposal)}'><button type='submit'>Add this calendar event</button></form></section>"
    )


def act_on_recommendation(link: Any, folder: Path | None, form: Mapping[str, str]) -> str:
    """The owner's click: the recommendation is built again from checked sources and must still propose exactly what was shown. The Core's
    Action Gateway decides whether it runs or needs approval; a run links to its execution record."""
    task_id = str(form.get("task", ""))
    found = recommendation_for(link, folder, task_id) if TASK_ID.fullmatch(task_id) else None
    proposal = (found or {}).get("proposal")
    if proposal is None or _proposal_digest(proposal) != form.get("digest"):
        return _alert("Nothing was done: the source or the proposal changed since it was shown. Ask again.")
    outcome = link.calendar_act(proposal["action"]["action"], proposal["action"]["payload"]) or {}
    back = f"<p><a href='/home?task={_e(task_id)}'>Back to the answer</a></p>"
    if outcome.get("status") == "needs_approval":
        return "<p role='status'>Waiting for your approval. Nothing was done yet. <a href='/actions'>Open the approval queue</a></p>" + back
    if outcome.get("status") != "done":
        return _alert("The Core did not add the event (it may already exist). Check the calendar and the receipts.") + back
    receipt = _e(outcome.get("action_id"))
    return f"<p role='status'>Done: the event was added. <a href='/actions?receipt={receipt}'>Execution record {receipt}</a></p>" + back


# ---- SRC-08: the optional filters of the Home search (POST /v1/fetch) ---------------------------------------------------------------------------
FETCH = "/v1/fetch"
FILTER_FIELDS = ("since", "until", "min_kb", "max_kb", "lat", "lon", "radius_km")
SEARCH_SOURCES = ("documents", "mail", "photos")  # what /v1/fetch can search; Finance and Health are never among them
SOURCE_NAMES = {"documents": "Documents", "mail": "Mail", "photos": "Photos", "finance": "Finance records", "health": "Health records"}
PHOTO_CAP = 500  # mirrors atlas_core.photo_index.FIND_LIMIT: a photo count at this cap means "at least"
PASSAGE_CAP = 100  # mirrors atlas_core.documents.RESULT_LIMIT (a test keeps them equal): the passages one text source returns
BYTES_PER_KB = 1024
_KB = re.compile(r"[0-9]{1,12}")
_NUMBER = re.compile(r"-?[0-9]{1,6}(?:\.[0-9]{1,8})?")
_PLACE_LIMITS = {"lat": 90.0, "lon": 180.0, "radius_km": 20040.0}


def filters_from_form(form: Mapping[str, str]) -> tuple[dict[str, Any], str | None]:
    """The Core's filters from the Home form, or a notice. A filter that cannot be read refuses the whole search: it is never silently dropped."""
    text = {name: str(form.get(name, "")).strip() for name in FILTER_FIELDS}
    filters: dict[str, Any] = {}
    for name, key, clock in (("since", "since", ""), ("until", "until", "T23:59:59+00:00")):  # "until" includes the whole day
        if text[name]:
            try:
                day = date.fromisoformat(text[name]).isoformat()
            except ValueError:
                return {}, "Give each date as YYYY-MM-DD. Nothing was searched."
            filters[key] = day + clock
    for name, key in (("min_kb", "min_bytes"), ("max_kb", "max_bytes")):
        if text[name]:
            if not _KB.fullmatch(text[name]):
                return {}, "Give each size as a whole number of KB. Nothing was searched."
            filters[key] = int(text[name]) * BYTES_PER_KB
    if filters.get("since", "") > filters.get("until", "9999") or filters.get("min_bytes", 0) > filters.get("max_bytes", float("inf")):
        return {}, "A filter starts after it ends. Nothing was searched."
    place = [text[name] for name in _PLACE_LIMITS]
    if any(place):
        refusal = "For a place give latitude, longitude and a radius in km. Nothing was searched."
        if not all(_NUMBER.fullmatch(value) for value in place):
            return {}, refusal
        near = [float(value) for value in place]
        if any(abs(value) > limit for value, limit in zip(near, _PLACE_LIMITS.values(), strict=True)) or near[2] <= 0:
            return {}, refusal
        filters["near"] = near
    return filters, None


def _filter_words(filters: Mapping[str, Any]) -> list[tuple[str, str]]:
    words = []
    if "since" in filters or "until" in filters:
        words.append(("time", f"taken {filters.get('since', 'any day')[:10]} to {filters.get('until', 'any day')[:10]} (UTC days, both included)"))
    if "min_bytes" in filters or "max_bytes" in filters:
        low, high = filters.get("min_bytes"), filters.get("max_bytes")
        words.append(("size", f"size {'any' if low is None else low} to {'any' if high is None else high} bytes"))
    if "near" in filters:
        lat, lon, radius = filters["near"]
        words.append(("place", f"within {radius:g} km of {lat:g}, {lon:g}"))
    return words


def _search_status(source: str, entry: Mapping[str, Any] | None, filters: Mapping[str, Any]) -> str:
    """One source's line: searched or why not, and whether its index is complete. Completed sources are shown too."""
    name = SOURCE_NAMES.get(source, source)
    if entry is None:
        return f"{_e(name)}: not searched, not set up in this Core."
    index = f"index {'complete' if entry.get('complete') else 'not complete'}, {_e(entry.get('total'))} items"
    if entry.get("searched"):
        matched = entry.get("matched", 0)
        cap = PHOTO_CAP if source == "photos" else PASSAGE_CAP
        capped = isinstance(matched, int) and matched >= cap
        count = f"at least {matched}" if capped else str(matched)
        rest = f" Only the best {cap} are returned; use more specific words to find others." if capped else ""
        return f"{_e(name)}: searched, {_e(count)} matched; {index}.{rest}"
    if entry.get("reason") == "filter_not_supported":
        unsupported = " and ".join(kind for kind, _ in _filter_words(filters))
        return f"{_e(name)}: skipped, it cannot apply the {_e(unsupported)} filter; {index}."
    return f"{_e(name)}: not searched, you have not allowed this source."


def _hit(hit: Mapping[str, Any]) -> str:
    source = str(hit.get("source_type"))
    raw = hit.get("detail")
    detail: dict[str, Any] = raw if isinstance(raw, dict) else {}
    facts = []
    if hit.get("when"):
        dated = {"exif": "taken", "file": "file changed"}.get(str(detail.get("date_source")), "dated")
        facts.append(f"{dated} {hit['when']}")
    if detail.get("size_bytes") is not None:
        facts.append(f"{detail['size_bytes']} bytes")
    if detail.get("latitude") is not None and detail.get("longitude") is not None:
        facts.append(f"at {detail['latitude']:g}, {detail['longitude']:g}")
    text = str(hit.get("text") or "")
    shown = f"<p style='white-space: pre-wrap'>{_e(text[:EXCERPT_LIMIT])}</p>" if text else ""
    cut = f"<small>{_e(EXCERPT_CUT)}</small>" if len(text) > EXCERPT_LIMIT else ""
    return (
        f"<li><span class='pill'>{_e(SOURCE_NAMES.get(source, source))}</span> <strong>{_e(hit.get('title') or hit.get('source_id'))}</strong>"
        f"<small> {_e(' · '.join(facts))}</small>{shown}{cut}</li>"
    )


def filtered_search(link: Any, query: str, filters: Mapping[str, Any]) -> str:
    """The Home search with filters: the Core searches the permitted sources and says which could not apply a filter. No model writes anything."""
    reply = link.post(FETCH, {"query": query.strip(), "filters": dict(filters)}) if link is not None else None
    if reply is None:
        return "<p role='alert'>The Core did not run that search.</p>"
    if reply.get("state") != "ok":
        return "<p role='alert'>Nothing is shown: a source's permission changed during the search. Search again.</p>"
    results = [hit for hit in reply.get("results") or [] if isinstance(hit, dict)]
    coverage = {str(entry.get("source_type")): entry for entry in reply.get("coverage") or [] if isinstance(entry, dict)}
    applied = "; ".join(words for _, words in _filter_words(filters))
    matched = sum(entry.get("matched") or 0 for entry in coverage.values())
    more = f"<p>Only the first {len(results)} of {matched} matches are shown. {NARROW}</p>" if matched > len(results) else ""
    listing = f"<ul class='results'>{''.join(_hit(hit) for hit in results)}</ul>" if results else "<p role='status'>No matches in the searched sources.</p>"
    return (
        f"<h2>{'Filtered search' if applied else 'Search results'}</h2><p>Filters: {_e(applied or 'none')}. No answer was written by a model.</p>{listing}{more}"
        f"{_sources_searched(coverage, filters)}"
    )


# ---- SRC-02 / DOC-03: the Home "Search only" path: the query language over documents read from disk at this moment -------------------------------
_OPERATORS = re.compile(r'["()*]|(?:^|\s)-|(?:^|\s)OR(?=\s|$)')
DIRECT_SHOWN = 50
NARROW = "Add words or use a quoted phrase to narrow the search and see the others."
QUERY_HELP = 'Words side by side must all appear; OR (capitals), ( ), -word, "exact phrase" and word* also work.'


def query_refusal(query: str) -> str | None:
    """Why the query cannot be searched, in words for the owner; None when it can. An unreadable query is never searched as something else."""
    text = query.strip()
    if not text:
        return "Type a word to search for."
    if len(text) > MAX_QUERY_CHARS:
        return f"The search is longer than {MAX_QUERY_CHARS} characters. Shorten it."
    try:
        compile_query(text)
    except QueryError as error:
        return str(error)
    return None


def has_operators(query: str) -> bool:
    return bool(_OPERATORS.search(query))


def refused(reason: str) -> str:
    return f"<p role='alert'>{_e(reason)} Nothing was searched.</p><p><small>{_e(QUERY_HELP)}</small></p>"


def _documents_allowed(link: Any) -> bool:
    """With a Core, documents are read only while its documents consent is current. Without one, the folder chosen at start is the owner's choice."""
    if link is None:
        return True
    fetch = getattr(link, "fetch", None)
    return fetch is not None and "documents" in active_sources(fetch(CONSENT_PATH))


def _direct_documents(link: Any, site: Any, query: str) -> tuple[str, set[str]]:
    """The documents folder read now (no index, no copy kept). Returns the HTML and the Core source ids of the files shown."""
    heading = "<h3>Documents, read from your folder just now</h3>"
    none: set[str] = set()
    off = f"{heading}<p role='status'>Documents: not read, you have not allowed this source.</p>", none
    if not _documents_allowed(link):
        return off
    if not site.folder_unchanged():
        return f"{heading}<p role='alert'>The documents folder is no longer the folder you chose. Nothing was read.</p>", none
    result = direct_search(site.docs, query)
    if not _documents_allowed(link):  # the last check, after the last read: a source withdrawn meanwhile shows nothing
        return off
    return heading + _listing(result), {source_id_for(hit.file) for hit in result.hits}


def _listing(result: Any) -> str:
    rows = "".join(
        f"<li><span class='pill'>Documents</span> <strong>{_e(hit.file)}</strong><small> {_e(hit.where)} {hit.line}</small>"
        f"<p style='white-space: pre-wrap'>{_e(hit.excerpt[:EXCERPT_LIMIT])}</p>"
        f"{'<small>' + _e(EXCERPT_CUT) + '</small>' if len(hit.excerpt) > EXCERPT_LIMIT else ''}</li>"
        for hit in result.hits[:DIRECT_SHOWN]
    )
    more = f"<p>Only the first {DIRECT_SHOWN} of {len(result.hits)} matching lines are shown. {NARROW}</p>" if len(result.hits) > DIRECT_SHOWN else ""
    listing = f"<ul class='results'>{rows}</ul>{more}" if rows else "<p role='status'>No matching line in the files read.</p>"
    notice = f"<p role='alert'>{_e(result.notice)}</p>" if result.notice else ""
    note = (
        f"<p><small>{result.read} file(s) read in full (.txt, .md, .pdf, .docx). Each line or paragraph is matched on its own. "
        "Nothing read here is saved.</small></p>"
        "<p><small>Hidden files and folders (names starting with a dot) and links (symlinks) are not read.</small></p>"
    )
    return notice + listing + note


# PRD-Q05: the bounds of one Ask's look through the folder. The first batch is always read. Further batches are read only while the time budget
# lasts, so an Ask stays interactive, and never past a hard cap: 2,000 files covers the 1,400-document design size (PRD-Q14) with room, and
# 200 MB (five first batches) bounds how much one question can pull from disk and hold as matching lines.
SHORTLIST_FILES = 200
SHORTLIST_BYTES = 40 * 1024 * 1024
SHORTLIST_MAX_FILES = 2_000
SHORTLIST_MAX_BYTES = 200 * 1024 * 1024
SHORTLIST_SECONDS = 5.0  # checked between files: one large file already being read is finished
SHORTLIST_ENTRIES = 10_000  # files and folders one look lists
EVIDENCE_LINES = 40


def documents_grant(link: Any) -> str:
    return _grant_of(link.fetch(CONSENT_PATH), "documents") if link is not None else ""


@dataclass(frozen=True)
class DocumentsRead:
    """One documents lookup of an Ask. `hits` are the matching lines read now (empty when nothing was read). `heading` and `body` are the
    section's own HTML, without any model answer; when nothing was read, `body` holds the labelled reason."""

    words: list[str]
    hits: list[Any]
    read: bool  # False when nothing was read: the body is the labelled reason
    heading: str
    body: str
    permitted: Callable[[], bool]  # still true while the owner's documents consent and the chosen folder stand


def read_documents(link: Any, site: Any, words: list[str]) -> DocumentsRead:
    """PRD-Q05: the documents shortlist of an Ask with nothing indexed. The folder is read now, within stated bounds; nothing is indexed or
    saved. Nothing is read unless the documents consent and the chosen folder stand, and they are checked again by `permitted`."""

    def permitted() -> bool:
        return _documents_allowed(link) and site.folder_unchanged()

    heading = "<h3>Documents, read from your folder just now</h3>"
    words = [word.casefold() for word in words]
    if not _documents_allowed(link):
        return DocumentsRead(words, [], False, heading, "<p role='status'>Documents: not read, you have not allowed this source.</p>", permitted)
    if not site.folder_unchanged():
        return DocumentsRead(
            words, [], False, heading, "<p role='alert'>The documents folder is no longer the folder you chose. Nothing was read.</p>", permitted
        )
    result = direct_search(
        site.docs,
        " OR ".join(words),
        prefer=words,
        max_files=SHORTLIST_MAX_FILES,
        max_bytes=SHORTLIST_MAX_BYTES,
        max_entries=SHORTLIST_ENTRIES,
        max_seconds=SHORTLIST_SECONDS,
        first=(SHORTLIST_FILES, SHORTLIST_BYTES),
    )
    tests = [compile_query(word) for word in words]
    result.hits.sort(key=lambda hit: -sum(test(hit.excerpt) for test in tests))  # lines holding more of the words are shown first
    bounds = (
        f"<p><small>One look lists at most {SHORTLIST_ENTRIES} files and folders, files named like your question first, then the newest. "
        f"A first batch reads at most {SHORTLIST_FILES} files and {SHORTLIST_BYTES // (1024 * 1024)} MB; further files are read for up to "
        f"{SHORTLIST_SECONDS:g} seconds of reading in all, "
        f"never past {SHORTLIST_MAX_FILES} files or {SHORTLIST_MAX_BYTES // (1024 * 1024)} MB. "
        f"Not supported here and not read: {result.unsupported} file(s) in other formats{' among those listed' if result.listing_limit else ''}. "
        "To ask about a particular file, use Ask about one file.</small></p>"
    )
    return DocumentsRead(words, list(result.hits), True, heading, _listing(result) + bounds, permitted)


def on_demand_documents(link: Any, site: Any, words: list[str], question: str) -> str:
    """PRD-Q05: the documents shortlist of an Ask with nothing indexed, with the local model's cited answer over its matching lines."""
    if site.docs is None or not words:
        return ""
    read = read_documents(link, site, words)
    if not read.read:  # not read: the labelled reason, nothing to answer over
        return f"{read.heading}{read.body}"
    answer = _model_answer(link, question.strip(), read.words, read.hits)
    if not read.permitted():  # withdrawn or replaced while reading or answering: show nothing
        return f"{read.heading}<p role='status'>Documents: not read, you have not allowed this source.</p>"
    return f"{answer}{folded(read.heading + read.body)}"


def _model_quotes(link: Any, question: str, words: list[str], hits: list[Any]) -> tuple[list[tuple[Any, str]], int, str]:
    """The matching lines, most of the question's words first, go to the Core's picked-text route. Returns (verified (hit, exact part) pairs, lines
    sent, why there is no answer). A quote counts only as an exact part of one of the sent lines."""
    if link is None or not hits:
        return [], 0, ""
    if not 1 <= len(question) <= COMPARE_QUESTION or not question.isprintable():
        return [], 0, f"It takes a question of at most {COMPARE_QUESTION} characters on one line."
    tests = [compile_query(word) for word in words]
    chosen: list[tuple[int, str, Any]] = []  # (start in the sent text, the line as sent, its hit)
    size = 0
    for hit in sorted(hits, key=lambda hit: -sum(test(hit.excerpt) for test in tests)):
        line = hit.excerpt.replace("\r", "")
        length = len(line.encode("utf-8"))
        if len(chosen) == EVIDENCE_LINES or size + length + 1 > COMPARE_BYTES or not line.strip() or "\x00" in line:
            continue
        start = chosen[-1][0] + len(chosen[-1][1]) + 1 if chosen else 0
        chosen.append((start, line, hit))
        size += length + 1
    if not chosen:
        return [], 0, "No matching line is small enough to send."
    text = "\n".join(line for _, line, _ in chosen)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    reply = link.post(FILE_ASK, {"text": text, "original_sha256": digest, "question": question})
    if reply is None:
        return [], len(chosen), "The Core did not answer: it was refused or no local model is available."
    items = []
    if reply.get("status") == "verified_quotes" and reply.get("original_sha256") == digest:
        for quote_text in (str(q) for q in reply.get("quotes") or []):
            at = text.find(quote_text) if quote_text.strip() else -1
            if at < 0:
                continue
            for start, line, hit in chosen:  # a quote running over several lines is shown line by line, each with its own place
                part = line[max(0, at - start) : max(0, at + len(quote_text) - start)]
                if part.strip():
                    items.append((hit, part))
    return items, len(chosen), "" if items else "Atlas could not verify an exact quote from the matching lines."


def _quote_item(hit: Any, part: str, also: str = "") -> str:
    return f"<li><span class='quote' style='white-space: pre-wrap'>{_e(part)}</span> <small>{_e(hit.file)}, {_e(hit.where)} {hit.line}{also}</small></li>"


def folded(how: str, said: str = "How this was found") -> str:
    """How something was found, closed until it is opened: the answer is what the owner reads first."""
    return f"<details class='searched'><summary>{said}</summary><div class='made'>{how}</div></details>" if how else ""


def _model_answer(link: Any, question: str, words: list[str], hits: list[Any], of: str = "files") -> str:
    """The cited answer of one source's matching lines, or why there is none."""
    items, sent, why = _model_quotes(link, question, words, hits)
    if why:
        return "<p class='reply' role='status'>I couldn’t confirm an answer. This is what I found:</p>" + folded(f"<p>Model answer: unavailable. {why}</p>")
    if not items:
        return ""
    left = f" {len(hits) - sent} further matching line(s) were not sent to it." if len(hits) > sent else ""
    return f"<ul class='citations quotes'>{''.join(_quote_item(hit, part) for hit, part in items)}</ul>" + folded(
        f"<p>Cited by your local model. Exact quotes only, chosen from {sent} matching line(s); the model saw nothing else of your {of}.{left}</p>"
    )


# ---- PRD-Q05: one opted-in research Ask over every permitted source, answered once with attribution --------------------------------------------
RESEARCH_PAGE_LINES = 12  # of one public page
_FIGURES = re.compile(r"\d+(?:[.,:/-]\d+)*")


@dataclass
class Found:
    """What one planned lookup gave: its lines (excerpt, file, where, line), how complete it was, or why it was unavailable."""

    name: str
    lines: list[Any]
    note: str
    complete: bool = True
    current: Callable[[], bool] = lambda: True


@dataclass(frozen=True)
class Line:
    excerpt: str
    file: str
    where: str
    line: int


def document_lines(link: Any, site: Any, words: list[str]) -> Found:
    name = "Documents"
    if site.docs is None or not words or not _documents_allowed(link) or not site.folder_unchanged():
        return Found(name, [], "unavailable: not read (not allowed, no folder or no word to look for).", False)
    result = direct_search(
        site.docs,
        " OR ".join(words),
        prefer=words,
        max_files=SHORTLIST_MAX_FILES,
        max_bytes=SHORTLIST_MAX_BYTES,
        max_entries=SHORTLIST_ENTRIES,
        max_seconds=SHORTLIST_SECONDS,
        first=(SHORTLIST_FILES, SHORTLIST_BYTES),
    )
    if result.state == "refused":
        return Found(name, [], f"unavailable: {result.reason}", False)
    left = result.over_bound or result.listing_limit or result.unreadable or result.unsupported or result.unlisted
    partial = bool(left) or result.state.startswith("partial")
    note = f"{result.read} file(s) read just now" + (
        "; partial: some files or matches were not read or not kept." if partial else "; complete for these words."
    )
    return Found(name, list(result.hits), note, not partial, lambda: _documents_allowed(link) and site.folder_unchanged())


def public_lines(link: Any, words: list[str]) -> Found:
    """One public lookup of `words`, which the caller has limited to words of the owner's own question. The page is dated or said to be undated."""
    name = "Public web"
    look = getattr(link, "public_lookup", None)
    if look is None or not words:
        return Found(name, [], "unavailable: nothing was sent.", False)
    query = " ".join(words)
    reply = look(query)
    page = reply.get("result")
    if not isinstance(page, dict):
        return Found(name, [], f"unavailable: {reply.get('message') or 'the lookup did not run.'}", False)
    published = page.get("published_at")
    dated = f"published {published}" if published else "no publication date reported"
    label = f"Public web, unverified: {page.get('domain')} ({dated}, read {page.get('retrieved_at')})"
    rows = [(n, text.strip()) for n, text in enumerate(str(page.get("text", "")).splitlines(), 1) if text.strip()]
    tests = [compile_query(word) for word in words]
    matching = [row for row in rows if any(test(row[1]) for test in tests)]
    lines = [Line(text, label, "line", n) for n, text in (matching or rows)[:RESEARCH_PAGE_LINES]]
    partial = " The page was cut short." if page.get("truncated") or len(matching or rows) > RESEARCH_PAGE_LINES else ""
    return Found(name, lines, f"sent \u201c{query}\u201d; one page, {dated}. One page is not a complete search.{partial}", False)


def research_block(link: Any, question: str, words: list[str], plan: list[tuple[str, str]], found: list[Found]) -> str:
    """The plan, each lookup's outcome, then one cited answer over all of them: a line held by two sources is sent once and names both."""
    seen: dict[str, Any] = {}
    also: dict[str, list[str]] = {}
    for source in found:
        if not source.current():  # withdrawn or replaced while the others were read: nothing of it goes to the model
            source.lines, source.note, source.complete = [], "unavailable: permission or folder changed while reading.", False
        for hit in source.lines:
            key = " ".join(hit.excerpt.split()).casefold()
            if key not in seen:
                seen[key] = hit
            elif hit.file != seen[key].file and hit.file not in also.setdefault(key, []):
                also[key].append(hit.file)
    items, sent, why = _model_quotes(link, question, words, list(seen.values()))
    if not all(source.current() for source in found):
        return "<h2>Research for your question</h2><p role='alert'>A permission or folder changed while Atlas was working, so nothing is shown.</p>"
    steps = "".join(f"<li>{_e(name)}: {_e(query)}</li>" for name, query in plan)
    outcomes = "".join(f"<li>{_e(source.name)}: {_e(source.note)}</li>" for source in found)
    head = (
        "<h2>Research for your question</h2><h3>Plan</h3>"
        + (f"<ul>{steps}</ul>" if steps else "<p role='status'>No local model planned a lookup.</p>")
        + f"<h3>Progress</h3><ul>{outcomes}</ul>"
    )
    if not items:
        return "<p class='reply' role='status'>I couldn’t confirm an answer.</p>" + folded(
            head + f"<p>Cited answer: unavailable. {why or 'No source gave a line to cite.'}</p>"
        )
    quoted = "".join(
        _quote_item(hit, part, "".join(f"; also in {_e(name)}" for name in also.get(" ".join(hit.excerpt.split()).casefold(), []))) for hit, part in items
    )
    figures = {hit.file: tuple(sorted(set(_FIGURES.findall(part)))) for hit, part in items if _FIGURES.search(part)}
    differ = (
        "<p role='status'>Possible conflict: the quoted sources give different figures or dates, and Atlas does not choose between them. "
        + " ".join(f"{_e(file)}: {_e(', '.join(values))}." for file, values in figures.items())
        + "</p>"
        if len(set(figures.values())) > 1
        else ""
    )
    missing = [source.name for source in found if not source.complete]
    complete = (
        f"<p role='status'>Uncertain: coverage is partial or unavailable for {_e(', '.join(missing))}, so this may not be the whole answer.</p>"
        if missing
        else "<p role='status'>Every planned lookup was complete for its words.</p>"
    )
    return f"<ul class='citations quotes'>{quoted}</ul>{differ}" + folded(
        f"{head}{complete}<p>Cited by your local model. Exact quotes only, chosen from {sent} line(s) of these lookups. Nothing was indexed or saved.</p>"
    )


def direct_only_search(link: Any, site: Any, query: str) -> str:
    """Home "Search only" without filters. Documents are read from disk, so an edit is seen by the next search with no scan. With a Core, plain
    words also search its saved index (mail, photos, other formats); operators apply to the documents read here only."""
    reason = query_refusal(query)
    if reason:
        return refused(reason)
    text = query.strip()
    documents, shown = _direct_documents(link, site, text)
    head = "<h2>Search results</h2><p>Filters: none. No answer was written by a model.</p>"
    head += f"<p><small>{_e(QUERY_HELP)}</small></p>{documents}"
    if link is None:
        return head + "<p><small>The Core is not connected: only the documents folder was searched.</small></p>"
    if has_operators(text):
        return head + (
            "<p><small>Mail, photos, other document formats and Finance and Health records were not searched: "
            "operators work only on the documents read above.</small></p>"
        )
    return head + _indexed_results(link, text, shown)


def _indexed_results(link: Any, query: str, shown: set[str]) -> str:
    reply = link.post(FETCH, {"query": query, "filters": {}})
    if reply is None:
        return "<p role='alert'>The Core did not run the search of the other sources.</p>"
    if reply.get("state") != "ok":
        return "<p role='alert'>Other sources are not shown: a source's permission changed during the search. Search again.</p>"
    test = compile_query(query)
    found = [hit for hit in reply.get("results") or [] if isinstance(hit, dict)]
    results = [hit for hit in found if hit.get("source_id") not in shown and ("text" not in hit or test(str(hit["text"])))]
    coverage = {str(entry.get("source_type")): entry for entry in reply.get("coverage") or [] if isinstance(entry, dict)}
    matched = sum(entry.get("matched") or 0 for entry in coverage.values())
    more = f"<p>Only the first {len(found)} of {matched} saved-index matches were looked at. {NARROW}</p>" if matched > len(found) else ""
    listing = f"<h3>From the saved index</h3><ul class='results'>{''.join(_hit(hit) for hit in results)}</ul>" if results else ""
    return listing + more + _sources_searched(coverage, {})


def _sources_searched(coverage: Mapping[str, Any], filters: Mapping[str, Any]) -> str:
    sources = [*SEARCH_SOURCES, *(source for source in coverage if source not in SEARCH_SOURCES)]
    status = "".join(f"<li>{_search_status(source, coverage.get(source), filters)}</li>" for source in sources)
    return f"<h2>Sources searched</h2><ul class='limits'>{status}<li>Finance records and Health records: not part of this search.</li></ul>"


def filter_controls(values: Mapping[str, str]) -> str:
    """The optional filter fields, part of the question form (form='home-ask'). Left empty, the question is answered as before."""

    def field(name: str, label: str, kind: str = "text") -> str:
        return f"<label>{label} <input form='home-ask' type='{kind}' name='{name}' value='{_e(values.get(name, ''))}'></label> "

    is_open = " open" if any(values.get(name) for name in FILTER_FIELDS) else ""
    return (
        f"<details class='filters'{is_open}><summary>Filters: time, size, place (optional)</summary>"
        "<p>With a filter, Atlas searches your sources and writes no answer. A source that cannot apply a filter is skipped and says so.</p>"
        f"<p>{field('since', 'Taken from', 'date')}{field('until', 'Taken to', 'date')}</p>"
        f"<p>{field('min_kb', 'Smallest size (KB, 1024 bytes)')}{field('max_kb', 'Largest size (KB)')}</p>"
        f"<p>{field('lat', 'Latitude')}{field('lon', 'Longitude')}{field('radius_km', 'Within (km)')}</p></details>"
        "<p><button type='submit' form='home-ask' name='search_only' value='1'>Search only (no answer), showing every source searched</button></p>"
    )


# ---- SRC-07 / UC-001: one reviewed document compared with the Finance records (POST /v1/picked-text/ask-with-domain) -------------------------------
COMPARE_BYTES = 12_000  # the Core's limit for one reviewed text
COMPARE_QUESTION = 400  # the Core's limit for the question
KEPT_COMPARISONS = 5
_AMOUNT = re.compile(r"(?<![\w.,-])-?[0-9]{1,12}\.[0-9]{2,6}(?![\w]|[.,][0-9])")
_CODE = "(EUR|USD|GBP|CHF|SEK|NOK|DKK|PLN|JPY|INR)"
_CURRENCY_AT = re.compile(rf"(?<![A-Z]){_CODE}(?![A-Z])")


def compare_controls(files: list[str]) -> str:
    """Step one: the owner picks one document and states the question. Nothing is read or sent until then."""
    options = "".join(f"<option>{_e(name)}</option>" for name in files)
    if not options:
        return ""
    return (
        "<details class='compare'><summary>Compare a document with your Finance records</summary>"
        "<form method='post' action='/compare/review'>"
        f"<label>Document <select name='file'>{options}</select></label> "
        f"<label>Question <input name='question' maxlength='{COMPARE_QUESTION}' required placeholder='Does the rent payment match the lease?'></label> "
        "<button type='submit'>Review the document text</button></form></details>"
    )


def _file_answer(name: str, question: str, text: str, digest: str, reply: Mapping[str, Any] | None) -> str:
    """Only quotes that are exactly in the text that was sent are shown, each with its line."""
    if reply is None:
        return _alert("The Core did not answer: it was refused or no local model is available.")
    quotes = [str(q) for q in reply.get("quotes") or [] if str(q) and str(q) in text]
    if reply.get("status") != "verified_quotes" or reply.get("original_sha256") != digest or not quotes:
        return _alert("No answer is shown: Atlas could not verify an exact quote from this file.")
    items = "".join(
        f"<li><span class='quote' style='white-space: pre-wrap'>{_e(q)}</span> <small>line {text.count(chr(10), 0, text.index(q)) + 1}</small></li>"
        for q in quotes
    )
    return (
        f"<h2>From {_e(name)}</h2><p>Question: {_e(question)}</p><ul class='citations'>{items}</ul>"
        f"<p><small>Exact quotes from this file only (SHA-256 {digest}). Nothing was indexed or saved.</small></p>"
    )


def file_ask(link: Any, folder: Path, name: str, question: str) -> str:
    """PRD-Q05: the chosen file's text goes to the Core's local model; only quotes the Core checked against that exact text are shown."""
    question = question.strip()
    if link is None or not 1 <= len(question) <= COMPARE_QUESTION or not question.isprintable():
        return _alert(f"Connect the Core and give a question of at most {COMPARE_QUESTION} characters on one line.")
    off = _alert("Documents are not allowed, so no file was read.") + "<p><a href='/consent'>Your data</a></p>"
    if not _documents_allowed(link):
        return off
    try:
        text, digest = document_text(folder, name)
    except (ValueError, OSError) as error:
        return _alert(str(error) if isinstance(error, ValueError) else "That document cannot be read.")
    reply = link.post(FILE_ASK, {"text": text, "original_sha256": digest, "question": question})
    # withdrawn while the model worked: nothing from the file is shown
    return _file_answer(name, question, text, digest, reply) if _documents_allowed(link) else off


def _grant_of(state: Any, source: str) -> str:
    grants = state.get("grants", []) if isinstance(state, dict) else []
    return next((str(g.get("grant_id")) for g in grants if isinstance(g, dict) and g.get("source_type") == source and not g.get("revoked")), "")


def _grants(link: Any) -> tuple[str, str]:
    """The current Finance grant and documents grant, from the Core's consent state. Empty when not allowed; nothing is turned on here."""
    state = link.fetch(CONSENT_PATH) if link is not None else None
    return _grant_of(state, "finance"), _grant_of(state, "documents")


def document_text(folder: Path, name: str) -> tuple[str, str]:
    """The owner's chosen document as text, with its SHA-256. Only a file directly in the documents folder, never through a link."""
    path = Path(folder) / name
    if Path(name).name != name or name.startswith(".") or path.is_symlink() or not path.is_file():
        raise ValueError("That document is not in your documents folder.")
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("That document is too large.")
    read = _text_units(path)
    if read is None or not read[1]:
        raise ValueError("That document cannot be read in full, so nothing was sent.")
    text = "\n".join(line for _, line, _ in read[0]).replace("\r", "")
    data = text.encode("utf-8")
    if not text.strip() or "\x00" in text or len(data) > COMPARE_BYTES:
        raise ValueError(f"At most {COMPARE_BYTES} bytes of readable text can be sent. This document was not sent.")
    return text, hashlib.sha256(data).hexdigest()


def _alert(text: str) -> str:
    return f"<p role='alert'>{_e(text)}</p>"


def _ready(link: Any, question: str) -> str | None:
    """Why a comparison cannot start, or None."""
    if link is None:
        return "The Core is not connected."
    if not 1 <= len(question) <= COMPARE_QUESTION or not question.isprintable():
        return f"Give a question of at most {COMPARE_QUESTION} characters on one line."
    finance, documents = _grants(link)
    if not finance or not documents:
        return "Comparing needs both Finance records and documents to be allowed. Nothing was read."
    return None


def compare_review(link: Any, folder: Path, name: str, question: str) -> str:
    """Step two: the exact text that would be compared, for the owner to check before it is sent."""
    question = question.strip()
    refusal = _ready(link, question)
    if refusal:
        return _alert(refusal) + "<p><a href='/consent'>Your data</a></p>"
    try:
        text, digest = document_text(folder, name)
    except (ValueError, OSError) as error:
        return _alert(str(error) if isinstance(error, ValueError) else "That document cannot be read.")
    return (
        f"<h2>Check the text of {_e(name)}</h2><p class='quote' style='white-space: pre-wrap'>{_e(text)}</p>"
        f"<p>Question: {_e(question)}</p><p>Only this text is compared, and only with your Finance records.</p>"
        "<form method='post' action='/compare/run'>"
        f"<input type='hidden' name='file' value='{_e(name)}'><input type='hidden' name='digest' value='{digest}'>"
        f"<input type='hidden' name='question' value='{_e(question)}'><button type='submit'>Compare this text with Finance</button></form>"
    )


def compare_run(link: Any, folder: Path, name: str, digest: str, question: str, kept: dict[str, dict[str, Any]]) -> str:
    """Step three: the reviewed text goes to the Core's signed reviewed-domain route. Only quotes the Core verified are shown."""
    question = question.strip()
    refusal = _ready(link, question)
    if refusal:
        return _alert(refusal)
    try:
        text, current = document_text(folder, name)
    except (ValueError, OSError):
        return _alert("That document cannot be read now. Nothing was compared.")
    if current != digest:
        return _alert("The document changed after you checked it. Nothing was compared; review it again.")
    finance, documents = _grants(link)
    reply = link.post(DOMAIN_ASK, {"text": text, "original_sha256": digest, "question": question, "domain": "finance", "grant_id": finance})
    if reply is None or _grants(link) != (finance, documents):
        return _alert("The Core did not run the comparison: it was refused, a permission changed, or no local model is available.")
    if reply.get("status") != "verified_quotes":
        limited = f" {SEARCH_LIMITED}" if reply.get("search_limit_reached") else ""
        return _alert("No comparison is shown: Atlas could not verify an exact quote from both the document and a Finance record." + limited)
    key = secrets.token_urlsafe(12)
    kept[key] = {"file": name, "digest": digest, "finance_grant": finance, "documents_grant": documents, "report": reply}
    for old in list(kept)[:-KEPT_COMPARISONS]:
        del kept[old]
    return comparison(key, kept[key], text)


SEARCH_LIMITED = "The Finance search reached its limit: other matching records may exist and were not read."


def _line_around(text: str, quote_text: str) -> str:
    at = text.find(quote_text)
    if at < 0:
        return quote_text
    start = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at + len(quote_text))
    return text[start : len(text) if end < 0 else end]


def _figure(quotes: list[str], context: list[str]) -> tuple[Decimal | None, str, str]:
    """(amount, amount as written, currency) when the quotes hold exactly one amount; otherwise (None, "", currency). Code only, never a model."""
    written = {Decimal(match): match for q in quotes for match in _AMOUNT.findall(q)}
    codes = {code for q in quotes for code in _CURRENCY_AT.findall(q)} or {code for line in context for code in _CURRENCY_AT.findall(line)}
    currency = codes.pop() if len(codes) == 1 else ""
    if len(written) != 1:
        return None, "", currency
    ((value, shown),) = written.items()
    return value, shown, currency


def _side(label: str, amount: str, currency: str, quotes: list[str], links: list[str]) -> str:
    value = f"<strong>{_e(' '.join(part for part in (currency, amount) if part))}</strong>" if amount else "no single amount in the quoted text"
    items = "".join(
        f"<li><span class='quote' style='white-space: pre-wrap'>{_e(q)}</span> <a href='{_e(link)}'>Open this source</a></li>"
        for q, link in zip(quotes, links, strict=True)
    )
    return f"<h3>{_e(label)}: {value}</h3><ul class='citations'>{items}</ul>"


AUTHORITY = (
    "<h3>Which is authoritative</h3><p>Not established. Neither quote says which source should win, and Atlas has no rule that ranks them. "
    "The Finance quote comes from your ledger records; the document quote comes from the text you reviewed. Atlas keeps both and changes neither.</p>"
)


def _searched(report: Mapping[str, Any]) -> str:
    """UC-001: what the Core says it searched, per source, as counts."""
    rows = "".join(
        f"<li>{_e('Finance records' if entry.get('source_type') == 'finance' else 'Your reviewed document')}: "
        f"{_e(entry.get('searched'))} of {_e(entry.get('total'))} searched, {'complete' if entry.get('complete') else 'not complete'}.</li>"
        for entry in report.get("coverage") or []
        if isinstance(entry, dict)
    )
    return f"<h3>Sources searched</h3><ul class='limits'>{rows}</ul>" if rows else "<p>The Core did not report what it searched.</p>"


def comparison(key: str, kept: Mapping[str, Any], text: str) -> str:
    report = kept["report"]
    file_quotes = [str(q) for q in report.get("file_quotes") or []]
    records = [c for c in report.get("domain_citations") or [] if isinstance(c, dict)]
    record_quotes = [str(c.get("quote")) for c in records]
    paid, paid_text, paid_currency = _figure(record_quotes, [])
    agreed, agreed_text, agreed_currency = _figure(file_quotes, [_line_around(text, q) for q in file_quotes])
    if paid is None or agreed is None:
        verdict = "<p role='status'>Atlas cannot compare these exactly: one side does not quote exactly one amount. Read both quotes.</p>"
    elif paid_currency and agreed_currency and paid_currency != agreed_currency:
        verdict = "<p role='status'>The currencies differ, so the amounts are not compared.</p>"
    else:
        note = "" if paid_currency and agreed_currency else " A currency is missing from one quote; check that both use the same one."
        if paid == agreed:
            verdict = f"<p role='status'>The two amounts are the same.{note}</p>"
        else:
            verdict = (
                f"<p role='status'><strong>Conflict:</strong> the sources disagree by {_e(paid_currency or agreed_currency)} {abs(paid - agreed):f}.{note}</p>"
            )

    def links(side: str, count: int) -> list[str]:
        return ["/source?" + urlencode({"compare": key, "side": side, "n": n}) for n in range(count)]

    left = report.get("left_out")
    return (
        "<h2>Finance record and your document</h2>"
        + verdict
        + _side("Finance record", paid_text, paid_currency, record_quotes, links("finance", len(records)))
        + _side(f"Document {kept['file']}", agreed_text, agreed_currency, file_quotes, links("file", len(file_quotes)))
        + AUTHORITY
        + _searched(report)
        + (f"<p role='status'>{_e(SEARCH_LIMITED)}</p>" if report.get("search_limit_reached") else "")
        + (
            f"<p><small>At least {_e(left)} further quotes or passages were not shown or read: a comparison reads and shows only a few from each "
            "side. Name the payment or date in the question to compare others.</small></p>"
            if left
            else ""
        )
        + "<p><small>Only your Finance records and this document were read. This comparison is not saved.</small></p>"
    )
