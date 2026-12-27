"""UC-061: a natural-language task that uses the local browser when a connector is not enough.

The owner's words go to the local model port (`planner`), which proposes one JSON plan. The plan is checked here and can only name pages on
the hosts the owner allowed, labels to look for, limits that the owner's own words contain, and a form draft whose values are facts the
owner supplied (the model is shown the fact names, never the values). Pages are read through `run_browser_workflow`, so the browser gate
(https, allowed public host, no redirect off it) applies to every read. Page text is untrusted data: it cannot change the plan.

A figure or term is reported only with the page line it came from; a missing or unreadable one is `unknown`, never guessed. A form is filled
and shown for review; nothing is sent until the owner grants the Action Gateway approval for that exact payload and calls `send_draft`.
The owner can see the progress, cancel, or take the browser over; while the owner has it Atlas makes no browser call."""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from .actions import ActionGateway
from .browser import MAX_FIELD_CHARS, Browser, BrowserSession, run_browser_workflow
from .egress import INSTRUCTION_LIKE

MAX_TASK_CHARS = 1000
MAX_SOURCES = 6
MAX_TERMS = 8
MAX_FIELDS = 20
MAX_LABEL_CHARS = 60
MAX_QUOTE_CHARS = 300
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_FINAL = ("cancelled", "failed", "submitted", "complete", "partial", "unavailable", "use_connector")


class _Stopped(Exception):
    pass


class _Recorder:
    """The browser with the last page's text kept as the page gave it, so a cited line is the page's own line."""

    def __init__(self, browser: Browser) -> None:
        self.browser, self.text = browser, ""

    def open(self, url: str) -> tuple[str, str]:
        """Open a URL in the browser task and keep the page text it returns."""
        final, self.text = self.browser.open(url)
        return final, self.text


def _keys(value: Any, required: set[str], optional: frozenset[str] = frozenset()) -> bool:
    return isinstance(value, dict) and required <= set(value) <= required | optional


def _short(value: Any, limit: int = MAX_LABEL_CHARS) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit and "\n" not in value


def _planned_url(url: Any, task: str, owner_urls: frozenset[str]) -> bool:
    """A query or fragment could carry data out, so the model may not invent one: it must be a URL the owner gave."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return not (parts.query or parts.fragment) or url in owner_urls or url in task.split()


def _constraint(item: Any, task: str) -> bool:
    """A limit must come from the owner's words: the model cannot set its own."""
    if not _keys(item, {"label"}, frozenset({"max", "min", "contains"})) or len(item) != 2 or not _short(item["label"]):  # noqa: PLR2004 - label and one limit
        return False
    if "contains" in item:
        return _short(item["contains"]) and item["contains"].casefold() in task.casefold()
    bound = item.get("max", item.get("min"))
    said = {Decimal(n.replace(",", "")) for n in _NUMBER.findall(task)}
    return isinstance(bound, int | float) and not isinstance(bound, bool) and Decimal(str(bound)) in said


def _plan_form_ok(form: Any, task: str, owner_urls: frozenset[str]) -> bool:
    """A planned form names an allowed address and a short control, with short non-password fields."""
    if not _keys(form, {"url", "control", "fields"}) or not _planned_url(form["url"], task, owner_urls) or not _short(form["control"]):
        return False
    fields = form["fields"]
    if not isinstance(fields, dict) or not 1 <= len(fields) <= MAX_FIELDS:
        return False
    # A password field would be left out of the approved payload, so a draft may never fill one.
    return all(_short(k) and _short(v) and "password" not in k.casefold() for k, v in fields.items())


def check_plan(text: str, task: str, owner_urls: frozenset[str] = frozenset()) -> dict[str, Any] | None:
    """The model's plan, or None when any part of it is not allowed (the whole plan is refused, never trimmed)."""
    try:
        plan = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None
    if not _keys(plan, {"sources"}, frozenset({"terms", "constraints", "form"})):
        return None
    sources, terms, limits = plan["sources"], plan.get("terms", []), plan.get("constraints", [])
    if not _plan_sources_ok(sources, task, owner_urls) or not _plan_terms_ok(terms, limits, task):
        return None
    form = plan.get("form")
    if form is not None and not _plan_form_ok(form, task, owner_urls):
        return None
    return {"sources": sources, "terms": list(dict.fromkeys([*terms, *(c["label"] for c in limits)])), "constraints": limits, "form": form}


def _plan_sources_ok(sources: Any, task: str, owner_urls: frozenset[str]) -> bool:
    """A non-empty, bounded, duplicate-free list of planned URLs, each allowed for this task."""
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES or not all(_planned_url(u, task, owner_urls) for u in sources):
        return False
    return len(set(sources)) == len(sources)


def _plan_terms_ok(terms: Any, limits: Any, task: str) -> bool:
    """Bounded lists of short terms and of constraints, each constraint valid for this task."""
    if not isinstance(terms, list) or not isinstance(limits, list):
        return False
    return len(terms) <= MAX_TERMS and len(limits) <= MAX_TERMS and all(_short(t) for t in terms) and all(_constraint(c, task) for c in limits)


def cited_terms(text: str, labels: Iterable[str]) -> dict[str, dict[str, str] | None]:
    """For each label, the value of the first `Label: value` line on the page and that line as its citation; None when there is none."""
    lines = [line.strip() for line in text.splitlines()]
    found: dict[str, dict[str, str] | None] = {}
    for label in labels:
        head = label.casefold() + ":"
        line = next((x for x in lines if x.casefold().startswith(head) and len(x) <= MAX_QUOTE_CHARS), None)
        found[label] = None if line is None or not line[len(head) :].strip() else {"value": line[len(head) :].strip(), "quote": line}
    return found


def meets(term: dict[str, str] | None, limit: Mapping[str, Any]) -> str:
    """yes, no or unknown. A value with no number, or with several, is unknown for a numeric limit."""
    if term is None:
        return "unknown"
    if "contains" in limit:
        return "yes" if limit["contains"].casefold() in term["value"].casefold() else "no"
    numbers = _NUMBER.findall(term["value"])
    if len(numbers) != 1:
        return "unknown"
    value = Decimal(numbers[0].replace(",", ""))
    ok = value <= Decimal(str(limit["max"])) if "max" in limit else value >= Decimal(str(limit["min"]))
    return "yes" if ok else "no"


class BrowserTask:
    """One owner task in the local browser. `run` does the research and prepares any draft; `send_draft` sends an approved draft."""

    def __init__(  # noqa: PLR0913 - each seam is keyword-only
        self,
        task: str,
        *,
        planner: Callable[[str], str],
        browser: Browser,
        gateway: ActionGateway,
        session: BrowserSession,
        allowed_hosts: frozenset[str],
        enabled: Callable[[], bool],
        facts: Mapping[str, str] | None = None,
        connector_for: Callable[[str], str | None] = lambda task: None,
        is_public: Callable[[str], bool] = lambda host: True,
        owner_urls: frozenset[str] = frozenset(),
        schemes: frozenset[str] = frozenset({"https"}),
    ) -> None:
        if not isinstance(task, str) or not task.strip() or len(task) > MAX_TASK_CHARS:
            raise ValueError("a task is 1 to 1000 characters")
        self.task = task
        self._planner, self._browser, self._gateway, self._session = planner, browser, gateway, session
        self._hosts, self._enabled, self._connector_for, self._is_public = allowed_hosts, enabled, connector_for, is_public
        self._facts = dict(facts or {})
        self._owner_urls, self._schemes = owner_urls, schemes
        self._key = f"browser-task-{uuid.uuid4().hex}"
        self._lock = threading.RLock()  # guards every state transition: a Stop or takeover is never overwritten by a step ending
        self._plan: dict[str, Any] | None = None
        self._steps: list[tuple[str, ...]] = []  # the draft's browser steps, kept for send_draft
        self.state, self.code = "ready", ""
        self._resume_to = "ready"
        self.progress: list[dict[str, str]] = []
        self.sources: list[dict[str, Any]] = []
        self.draft: dict[str, Any] | None = None
        self.connector = ""

    def status(self) -> dict[str, Any]:
        """What the owner can inspect at any time: the state, each step, each source with its cited lines, and the draft."""
        plan = self._plan or {}
        results = [
            {"url": s["url"], "meets": {c["label"]: meets(s["terms"].get(c["label"]), c) for c in plan.get("constraints", [])}}
            for s in self.sources
            if s["status"] == "read"
        ]
        return {
            "state": self.state,
            "code": self.code,
            "connector": self.connector,
            "constraints": list(plan.get("constraints", [])),
            "progress": list(self.progress),
            "sources": list(self.sources),
            "results": results,
            "draft": self.draft,
        }

    def cancel(self) -> None:
        """Cancel the browser task and release its browser."""
        with self._lock:
            if self.state in ("submitted", "cancelled"):
                return
            if self.draft is not None:
                self._gateway.decline(self.draft["approval_id"], by_owner=True)
            self.state, self.code = "cancelled", "owner_cancelled"

    def take_over(self) -> None:
        """The owner takes the browser back. Atlas makes no browser call until `hand_back`."""
        with self._lock:
            if self.state in ("ready", "working", "review"):
                self._resume_to = "review" if self.state == "review" else "ready"
                self.state = "owner_control"

    def hand_back(self) -> None:
        """Hand the browser back to the owner and end the task."""
        with self._lock:
            if self.state == "owner_control":
                self.state = self._resume_to

    def _checkpoint(self) -> None:
        if self.state in ("cancelled", "owner_control"):
            raise _Stopped

    def _note(self, step: str, outcome: str) -> None:
        self.progress.append({"step": step, "outcome": outcome})

    def _end(self, state: str, code: str = "") -> dict[str, Any]:
        """Record where the run got to. A cancel or takeover made while a page was loading is kept; a send that happened is always recorded."""
        with self._lock:  # the check and the write are one step, so a concurrent cancel cannot land between them and be overwritten
            if self.state == "cancelled" and state != "submitted":
                if self.draft is not None:
                    self._gateway.decline(self.draft["approval_id"], by_owner=True)
                return self.status()
            if self.state == "owner_control" and state == "review":
                self._resume_to, self.code = "review", code
                return self.status()
            self.state, self.code = state, code
            return self.status()

    def run(self) -> dict[str, Any]:  # noqa: PLR0911 - one return per stop point; the lock recheck adds one
        """Research and draft. Returns the status; after `hand_back` it continues where it stopped."""
        if self.state != "ready":
            return self.status()
        if (connector := self._connector_for(self.task)) is not None:
            self.connector = connector
            return self._end("use_connector", "connector_is_suitable")
        if not self._enabled():
            return self._end("unavailable", "web_research_off")
        with self._lock:  # only a task still ready may start; a Stop or takeover that arrived meanwhile is kept
            if self.state != "ready":
                return self.status()
            self.state = "working"
        try:
            if self._plan is None:
                stopped = self._make_plan()
                if stopped is not None:
                    return stopped
            assert self._plan is not None  # nosec B101
            for url in self._plan["sources"][len(self.sources) :]:
                self._checkpoint()
                self.sources.append(self._read(url))
            return self._finish()
        except _Stopped:
            return self.status()

    def _make_plan(self) -> dict[str, Any] | None:
        prompt = json.dumps({"task": self.task, "allowed_hosts": sorted(self._hosts), "owner_fact_names": sorted(self._facts)})
        try:
            text = self._planner(prompt)
        except Exception:  # noqa: BLE001 - the model port's failure is a code; its text could carry content
            return self._end("unavailable", "model_unavailable")
        self._checkpoint()
        self._plan = check_plan(text, self.task, self._owner_urls)
        if self._plan is None:
            return self._end("failed", "bad_plan")
        self._note("plan", "checked")
        return None

    def _read(self, url: str) -> dict[str, Any]:
        recorder = _Recorder(self._browser)
        entry: dict[str, Any] = {"url": url, "status": "unavailable", "terms": {}, "instruction_like": False}
        try:
            done = run_browser_workflow(
                recorder,  # type: ignore[arg-type]  # an open step only opens
                [("open", url)],
                allowed_hosts=self._hosts,
                gateway=self._gateway,
                is_public=self._is_public,
                checkpoint=self._checkpoint,
                schemes=self._schemes,
            )
        except _Stopped:
            raise
        except Exception:  # noqa: BLE001 - one page that cannot be read makes the result partial
            self._note(url, "unavailable")
            return entry
        if done.status != "completed":
            entry["status"] = "blocked"
            self._note(url, done.code)
            return entry
        if not recorder.text.strip():
            self._note(url, "empty_page")
            return entry
        assert self._plan is not None  # nosec B101
        entry.update(status="read", terms=cited_terms(recorder.text, self._plan["terms"]), instruction_like=bool(INSTRUCTION_LIKE.search(recorder.text)))
        self._note(url, "read")
        return entry

    def _finish(self) -> dict[str, Any]:
        assert self._plan is not None  # nosec B101
        read = [s for s in self.sources if s["status"] == "read"]
        if not read:
            return self._end("unavailable", "no_source_read")
        complete = len(read) == len(self.sources) and all(all(s["terms"].values()) for s in read)
        form = self._plan["form"]
        if form is None:
            return self._end("complete" if complete else "partial", "" if complete else "sources_or_terms_missing")
        missing = sorted({key for key in form["fields"].values() if not self._facts.get(key) or len(self._facts[key]) > MAX_FIELD_CHARS})
        if missing:
            self._note("draft", "missing_owner_facts")
            self.draft = None
            return self._end("partial", "missing_owner_facts:" + ",".join(missing))
        self._checkpoint()
        values = {selector: self._facts[key] for selector, key in form["fields"].items()}
        self._steps = [("open", form["url"]), *(("fill", k, v) for k, v in values.items()), ("press", form["control"])]
        return self._act(None, complete)

    def send_draft(self, approval_id: str) -> dict[str, Any]:
        """Send the reviewed draft. The owner must have granted this approval; a changed page or value needs a new review."""
        if self.state != "review" or self.draft is None or not self._enabled():
            return self.status()
        try:
            return self._act(approval_id, self.draft["research_complete"])
        except _Stopped:
            return self.status()

    def _act(self, approval_id: str | None, complete: bool) -> dict[str, Any]:
        press = len(self._steps) - 1
        try:
            done = run_browser_workflow(
                self._browser,
                self._steps,
                allowed_hosts=self._hosts,
                gateway=self._gateway,
                is_public=self._is_public,
                checkpoint=self._checkpoint,
                session=self._session,
                approvals={press: approval_id} if approval_id else {},
                key_prefix=self._key,
                schemes=self._schemes,
            )
        except _Stopped:
            raise
        except Exception:  # noqa: BLE001 - a page that cannot be opened or filled: the draft is not sent
            return self._end("failed", "form_unavailable")
        if done.status == "needs_approval":
            outcome = done.outcomes[-1]
            self.draft = {
                "url": self._steps[0][1],
                "approval_id": outcome.approval_id,
                "exact_payload": outcome.exact_payload,
                "research_complete": complete,
                "sent": False,
            }
            self._note("draft", "ready_for_review")
            return self._end("review", "" if complete else "sources_or_terms_missing")
        if done.status != "completed":
            self._note("submit" if approval_id else "draft", done.code)
            return self._end("failed", done.code)
        assert self.draft is not None  # nosec B101
        self.draft = {**self.draft, "sent": True}
        self._note("submit", "done")
        return self._end("submitted")
