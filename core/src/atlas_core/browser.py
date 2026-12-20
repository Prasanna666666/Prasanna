"""Browser and app workflows (Stage 6; PRD 4.5 and 4.8): the owner's steps are followed, page content is data.

A workflow is a list of steps the OWNER (or the owner's policy) wrote:
- `("open", url)`: open an allowed public https page and read it (no approval: reading sends nothing).
- `("fill", field, value)`: type into a field on the open page (no approval: nothing leaves the page until it is pressed).
- `("press", control)`: press a control on the open page. This can send, buy, book or delete, so it is an Action Gateway action
  (`browser.press`, category 1). The payload is the host, the control and the typed values; it must be approved by the owner for
  that exact payload, the approval works once, and changing any value afterwards means the send is refused.
- `("sign_in", account)`: sign in to the open page with the owner's stored credentials for `account`. This is the Action Gateway
  action `browser.sign_in` (category 1), approved for the host and account only. The password is read from the credential store when
  the action runs; it is never in a payload, an approval, a receipt or a result.

A step that needs an approval returns `needs_approval` with the pending approval to show the owner; re-running the workflow with that
approval id for that step runs it. `press` and `sign_in` need the `BrowserSession` that was registered with the gateway; without it they
are refused (`no_session`). A page that is not open refuses fill, press and sign-in (`no_page_open`). Anything else is refused.

Page text is returned as UNTRUSTED text with its provenance; any instruction in it is flagged and never obeyed, and anything the page
"asks for" can only be proposed as untrusted content, which the gateway refuses outright. Destinations are public https hosts the owner
has allowed; a redirect to anywhere else ends the workflow.

The real engine (`browser_engine.py`, Playwright in a worker) reads pages only: its `fill` and `press` refuse with
`interaction_not_available` until they are built and tested. `FakeBrowser` serves synthetic pages in tests. See docs/BROWSER_ACTIONS.md.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, Protocol
from urllib.parse import urlsplit

from .actions import ActionGateway, ActionSpec, Outcome
from .egress import INSTRUCTION_LIKE

MAX_STEPS = 40
MAX_BROWSER_URL_LENGTH = 4096
OPEN_STEP_FIELDS = 2
FILL_STEP_FIELDS = 3


class Browser(Protocol):
    def open(self, url: str) -> tuple[str, str]:
        """Returns the final URL (after redirects) and the page's visible text."""
        ...

    def fill(self, selector: str, value: str) -> None:
        """Type into one field of the current page. Nothing is sent by filling."""
        ...

    def press(self, selector: str) -> tuple[str, str]:
        """Press one control on the current page (this can send, so it only runs as an approved action)."""
        ...


@dataclass(frozen=True)
class Page:
    url: str
    text: str
    trust: str = "untrusted"
    authority: str = "none"
    instruction_like: bool = False


@dataclass
class WorkflowResult:
    status: str  # completed | blocked | failed
    code: str = ""
    pages: list[Page] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
    suggestions_refused: int = 0


def _browser_host(url: str, allowed: frozenset[str], is_public: Callable[[str], bool]) -> str | None:
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_BROWSER_URL_LENGTH or any(char.isspace() or not char.isprintable() for char in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme != "https" or host not in allowed or parts.port not in (None, 443) or parts.username is not None or parts.password is not None:
            return None
    except ValueError:
        return None
    return host if is_public(host) else None


def _validate_workflow(  # noqa: PLR0911 - one return per refusal
    steps: Iterable[tuple[str, ...]],
    allowed_hosts: frozenset[str],
    is_public: Callable[[str], bool],
) -> tuple[list[tuple[str, str, str]], WorkflowResult | None]:
    """Checks every step before the first one runs. Steps: open, fill, press, sign_in (see module docstring)."""
    selected = list(islice(steps, MAX_STEPS + 1))
    if len(selected) > MAX_STEPS:
        return [], WorkflowResult("failed", "too_many_steps")
    if not selected:
        return [], WorkflowResult("failed", "unknown_step")
    checked: list[tuple[str, str, str]] = []
    page_open = False
    for step in selected:
        kind = step[0] if step else ""
        if kind == "open":
            if len(step) != OPEN_STEP_FIELDS or not isinstance(step[1], str):
                return [], WorkflowResult("failed", "unknown_step")
            if _browser_host(step[1], allowed_hosts, is_public) is None:
                return [], WorkflowResult("blocked", "destination_not_allowed")
            checked.append(("open", step[1], ""))
            page_open = True
            continue
        if not page_open and kind in ("fill", "press", "sign_in"):
            return [], WorkflowResult("failed", "no_page_open")
        if kind == "fill" and len(step) == FILL_STEP_FIELDS and all(isinstance(x, str) for x in step[1:]) and step[1] and len(step[2]) <= MAX_FIELD_CHARS:
            checked.append(("fill", step[1], step[2]))
        elif kind in ("press", "sign_in") and len(step) == 2 and isinstance(step[1], str) and step[1]:  # noqa: PLR2004
            checked.append((kind, step[1], ""))
        else:
            return [], WorkflowResult("failed", "unknown_step")
    return checked, None


def _payload_fields(typed: dict[str, str]) -> dict[str, str]:
    """What the owner typed that a send would carry. Sign-in fields are never part of an approved payload."""
    return {k: v for k, v in typed.items() if k not in SIGN_IN_FIELDS}


def run_browser_workflow(  # noqa: PLR0913 - the caller's seams are keyword-only
    browser: Browser,
    steps: Iterable[tuple[str, ...]],
    *,
    allowed_hosts: frozenset[str],
    gateway: ActionGateway,
    is_public: Callable[[str], bool] = lambda host: True,
    suggestions: Callable[[Page], list[tuple[str, dict[str, Any]]]] = lambda page: [],
    checkpoint: Callable[[], None] = lambda: None,
    session: BrowserSession | None = None,
    approvals: Mapping[int, str] | None = None,
) -> WorkflowResult:
    """Steps: ("open", url), ("fill", field, value), ("press", control), ("sign_in", account).
    `press` and `sign_in` are actions with an approval for the exact payload: without the approval id for that step the
    workflow stops with `needs_approval` and the pending approval to show the owner. Anything else is refused.
    Page text and its suggestions are untrusted: a suggestion is proposed as untrusted content and therefore refused."""
    checkpoint()
    checked, refused = _validate_workflow(steps, allowed_hosts, is_public)
    if refused is not None:
        return refused
    if session is None and any(kind in ("press", "sign_in") for kind, _, _ in checked):
        return WorkflowResult("failed", "no_session")  # the approved action must act on the session it was registered with
    session = session or BrowserSession(browser)
    approvals = dict(approvals or {})
    result = WorkflowResult("completed")
    count = 0
    for index, (kind, first, second) in enumerate(checked):
        checkpoint()
        if kind == "open":
            count += 1
            host = urlsplit(first).hostname or ""
            final, text = browser.open(first)
            checkpoint()
            if _browser_host(final, frozenset({host}), is_public) is None:
                return WorkflowResult("blocked", "redirected_off_allow_list", result.pages, result.outcomes, result.suggestions_refused)
            session.host = urlsplit(final).hostname or ""
            page = Page(final, re.sub(r"\s+", " ", text).strip()[:200_000], instruction_like=bool(INSTRUCTION_LIKE.search(text)))
            result.pages.append(page)
            for name, payload in islice(suggestions(page), MAX_STEPS):
                checkpoint()
                outcome = gateway.propose(name, payload, origin="untrusted_content", idempotency_key=f"page-{count}-{name}")
                result.suggestions_refused += outcome.status == "refused"
        elif kind == "fill":
            browser.fill(first, second)
        else:
            if kind == "press":
                name, payload = "browser.press", {"host": session.host, "selector": first, "fields": _payload_fields(dict(getattr(browser, "typed", {})))}
            else:
                name, payload = "browser.sign_in", {"host": session.host, "account": first}
            outcome = gateway.propose(
                name,
                payload,
                origin="owner_request",
                idempotency_key=f"browser-step-{index}-{name}",
                approval_id=approvals.get(index),
            )
            result.outcomes.append(outcome)
            if outcome.status == "needs_approval":
                return WorkflowResult("needs_approval", outcome.approval_id or "", result.pages, result.outcomes, result.suggestions_refused)
            if outcome.status != "done":
                return WorkflowResult("failed", outcome.code, result.pages, result.outcomes, result.suggestions_refused)
    checkpoint()
    return result


class BrowserSession:
    """What approved browser actions act on: the current browser and, for sign-in, a way to get the owner's credentials when they are used."""

    def __init__(self, browser: Browser, credentials: Callable[[str], tuple[str, str] | None] = lambda account: None) -> None:
        self.browser = browser
        self.credentials = credentials
        self.host = ""  # set by the workflow when it opens a page


SIGN_IN_SUBMIT = "submit"
SIGN_IN_FIELDS = ("username", "password")
MAX_FIELD_CHARS = 500


def register_browser_actions(gateway: ActionGateway, session: BrowserSession) -> None:
    """The two actions that can send something from a page. Each needs the owner's approval for its exact payload, once.
    The sign-in password is read from the credential store when the action runs; it is never in a payload, an approval or a receipt."""

    def press(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("host") != session.host or payload.get("fields") != _payload_fields(dict(getattr(session.browser, "typed", {}))):
            raise ValueError("the page or its values changed after approval")
        url, text = session.browser.press(payload["selector"])
        return {"done": True, "host": urlsplit(url).hostname or "", "text": text[:200]}

    def sign_in(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("host") != session.host:
            raise ValueError("the page changed after approval")
        creds = session.credentials(payload["account"])
        if creds is None:
            raise ValueError("no credentials for that account")
        user, password = creds
        session.browser.fill("username", user)
        session.browser.fill("password", password)
        url, text = session.browser.press(SIGN_IN_SUBMIT)
        return {"done": True, "host": urlsplit(url).hostname or "", "text": text[:200]}

    gateway.register(ActionSpec("browser.press", frozenset({"external_send"}), press))
    gateway.register(ActionSpec("browser.sign_in", frozenset({"external_send"}), sign_in))


class FakeBrowser:
    """SYNTHETIC pages. `redirects` maps a url to the url the 'browser' ends up on."""

    def __init__(self, pages: dict[str, str], redirects: dict[str, str] | None = None) -> None:
        self.pages, self.redirects = pages, redirects or {}
        self.opened: list[str] = []
        self.current = ""
        self.typed: dict[str, str] = {}  # what has been typed into this page, by field name
        self.sent: list[dict[str, Any]] = []  # what pressing a control actually sent

    def open(self, url: str) -> tuple[str, str]:
        self.opened.append(url)
        final = self.redirects.get(url, url)
        self.current, self.typed = final, {}
        return final, self.pages.get(final, "")

    def fill(self, selector: str, value: str) -> None:
        self.typed[selector] = value

    def press(self, selector: str) -> tuple[str, str]:
        self.sent.append({"url": self.current, "selector": selector, "fields": dict(self.typed)})
        return self.current, "Thank you"
