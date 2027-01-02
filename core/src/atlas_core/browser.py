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

The real engine (`browser_engine.py`, Playwright Chromium in a worker) runs fill, press and sign-in. A page's own requests can still
only read: the one POST allowed is the navigation of an approved press, to an allowed host. `FakeBrowser` serves synthetic pages in
unit tests. See docs/BROWSER_ACTIONS.md.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, Protocol
from urllib.parse import urlsplit

from .actions import ActionGateway, ActionSpec, Outcome
from .browser_engine import BrowserBlocked
from .egress import INSTRUCTION_LIKE

MAX_STEPS = 40
MAX_BROWSER_URL_LENGTH = 4096
OPEN_STEP_FIELDS = 2
FILL_STEP_FIELDS = 3


class Browser(Protocol):
    """Browser interface for opening pages and submitting forms."""

    def open(self, url: str) -> tuple[str, str]:
        """Returns the final URL (after redirects) and the page's visible text."""
        ...

    def fill(self, selector: str, value: str) -> None:
        """Type into one field of the current page. Nothing is sent by filling."""
        ...

    def press(self, selector: str, expect: dict[str, Any] | None = None) -> tuple[str, str]:
        """Press one control on the current page (this can send, so it only runs as an approved action). `expect` is the endpoint and the
        exact form values the approval bound; the engine refuses any other request the press makes (CON-04)."""
        ...

    def form(self, selector: str) -> tuple[str, str, str, list[list[str]]]:
        """Read only, no navigation: the action URL and method of the form that holds the control, the page's visible text
        (the terms shown), and the form's values as the browser would send them. An approved press is bound to these and revalidated
        against them right before it is submitted."""
        ...


def _form_terms(action: str, method: str, text: str, entries: list[list[str]]) -> dict[str, Any]:
    """What an approval binds for a press: where the form posts, how, a digest of the terms the owner was shown, and the values it sends."""
    return {
        "action": action,
        "method": method.upper(),
        "terms": hashlib.sha256(text.encode()).hexdigest(),
        "entries": [[str(k), str(v)] for k, v in entries],
    }


@dataclass(frozen=True)
class Page:
    """A page the browser has loaded: its URL and visible text."""

    url: str
    text: str
    trust: str = "untrusted"
    authority: str = "none"
    instruction_like: bool = False


@dataclass
class WorkflowResult:
    """Result of a browser workflow: its status and a code explaining it."""

    status: str  # completed | blocked | failed
    code: str = ""
    pages: list[Page] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
    suggestions_refused: int = 0


def _browser_host(url: str, allowed: frozenset[str], is_public: Callable[[str], bool], schemes: frozenset[str] = frozenset({"https"})) -> str | None:
    """The host of an allowed destination, or None. Production uses https on the default port only; a test may allow http on a
    local address (`schemes`), and then any port."""
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_BROWSER_URL_LENGTH or any(char.isspace() or not char.isprintable() for char in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        default_port = parts.scheme == "https" and parts.port in (None, 443)
        if (
            parts.scheme not in schemes
            or host not in allowed
            or not (default_port or parts.scheme != "https")
            or parts.username is not None
            or parts.password is not None
        ):
            return None
    except ValueError:
        return None
    return host if is_public(host) else None


def _check_open(
    step: tuple[str, ...], allowed_hosts: frozenset[str], is_public: Callable[[str], bool], schemes: frozenset[str]
) -> tuple[str, str, str] | WorkflowResult:
    """An open step is checked: its address is well formed and its host is allowed, or the refusal for it."""
    if len(step) != OPEN_STEP_FIELDS or not isinstance(step[1], str):
        return WorkflowResult("failed", "unknown_step")
    if _browser_host(step[1], allowed_hosts, is_public, schemes) is None:
        return WorkflowResult("blocked", "destination_not_allowed")
    return ("open", step[1], "")


def _check_fill(step: tuple[str, ...]) -> tuple[str, str, str] | None:
    """A fill step with a field name and a bounded value, or None when the step is not a well-formed fill."""
    if len(step) == FILL_STEP_FIELDS and all(isinstance(x, str) for x in step[1:]) and step[1] and len(step[2]) <= MAX_FIELD_CHARS:
        return ("fill", step[1], step[2])
    return None


def _check_press_or_sign_in(step: tuple[str, ...]) -> tuple[str, str, str] | None:
    """A press or sign-in step with its one target, or None when it is not well formed."""
    kind = step[0]
    if len(step) == 2 and isinstance(step[1], str) and step[1]:  # noqa: PLR2004
        return (kind, step[1], "")
    return None


def _check_expect(step: tuple[str, ...], checked: list[tuple[str, str, str]]) -> tuple[str, str, str] | None:
    """An expected outcome, allowed only directly after a press or sign-in step, with a bounded text."""
    if (
        len(step) == _EXPECT_STEP_LENGTH
        and isinstance(step[1], str)
        and step[1]
        and len(step[1]) <= MAX_FIELD_CHARS
        and checked
        and checked[-1][0] in ("press", "sign_in")
    ):
        return ("expect", step[1], "")  # the owner's expected outcome of the act just before it
    return None


def _check_step(
    step: tuple[str, ...],
    checked: list[tuple[str, str, str]],
    page_open: bool,
    allowed_hosts: frozenset[str],
    is_public: Callable[[str], bool],
    schemes: frozenset[str],
) -> tuple[str, str, str] | WorkflowResult:
    """One step as (kind, value, typed text), or the refusal for it. Fill, press, sign-in and expect need an open page first."""
    kind = step[0] if step else ""
    if kind == "open":
        return _check_open(step, allowed_hosts, is_public, schemes)
    if not page_open and kind in ("fill", "press", "sign_in"):
        return WorkflowResult("failed", "no_page_open")
    checked_step: tuple[str, str, str] | None = None
    if kind == "fill":
        checked_step = _check_fill(step)
    elif kind in ("press", "sign_in"):
        checked_step = _check_press_or_sign_in(step)
    elif kind == "expect":
        checked_step = _check_expect(step, checked)
    return checked_step if checked_step is not None else WorkflowResult("failed", "unknown_step")


def _validate_workflow(
    steps: Iterable[tuple[str, ...]],
    allowed_hosts: frozenset[str],
    is_public: Callable[[str], bool],
    schemes: frozenset[str] = frozenset({"https"}),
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
        result = _check_step(step, checked, page_open, allowed_hosts, is_public, schemes)
        if isinstance(result, WorkflowResult):
            return [], result
        page_open = page_open or result[0] == "open"
        checked.append(result)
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
    schemes: frozenset[str] = frozenset({"https"}),
    key_prefix: str = "browser",
) -> WorkflowResult:
    """Steps: ("open", url), ("fill", field, value), ("press", control), ("sign_in", account), and ("expect", phrase) right after a press or sign_in:
    the page that act returned must contain the phrase, or the workflow stops with `outcome_not_verified` (the act has already run; its outcome is in `outcomes`).
    `press` and `sign_in` are actions with an approval for the exact payload: without the approval id for that step the
    workflow stops with `needs_approval` and the pending approval to show the owner. Anything else is refused.
    Page text and its suggestions are untrusted: a suggestion is proposed as untrusted content and therefore refused."""
    checkpoint()
    checked, refused = _validate_workflow(steps, allowed_hosts, is_public, schemes)
    if refused is not None:
        return refused
    if session is None and any(kind in ("press", "sign_in") for kind, _, _ in checked):
        return WorkflowResult("failed", "no_session")  # the approved action must act on the session it was registered with
    session = session or BrowserSession(browser)
    approvals = dict(approvals or {})
    result = WorkflowResult("completed")
    count = 0
    act_text: str | None = None  # the page text the last act returned, for the expect step that must follow it
    for index, (kind, first, second) in enumerate(checked):
        checkpoint()
        if kind == "expect":
            if act_text is None or first not in act_text:  # the act ran, but its page does not show the expected outcome
                return WorkflowResult("failed", "outcome_not_verified", result.pages, result.outcomes, result.suggestions_refused)
            act_text = None
        elif kind == "open":
            count += 1
            stopped = _open_step(browser, session, result, first, count, suggestions, gateway, checkpoint=checkpoint, is_public=is_public, schemes=schemes)
            if stopped is not None:
                return stopped
        elif kind == "fill":
            browser.fill(first, second)
            session.fields[first] = second
        else:
            stopped, act_text = _act_step(gateway, session, kind, first, index, approvals, result, key_prefix=key_prefix)
            if stopped is not None:
                return stopped
    return result


def _open_step(  # noqa: PLR0913 - each collaborator the step needs is passed explicitly
    browser: Browser,
    session: BrowserSession,
    result: WorkflowResult,
    url: str,
    count: int,
    suggestions: Callable[[Page], list[tuple[str, dict[str, Any]]]],
    gateway: ActionGateway,
    *,
    checkpoint: Callable[[], None],
    is_public: Callable[[str], bool],
    schemes: frozenset[str],
) -> WorkflowResult | None:
    """Open one allowed page. A redirect off the allow list stops the workflow; each suggestion the page offers is proposed as untrusted content."""
    session.fields = {}  # what was typed belongs to the page it was typed on
    host = urlsplit(url).hostname or ""
    final, text = browser.open(url)
    checkpoint()
    if _browser_host(final, frozenset({host}), is_public, schemes) is None:
        return WorkflowResult("blocked", "redirected_off_allow_list", result.pages, result.outcomes, result.suggestions_refused)
    session.host = urlsplit(final).hostname or ""
    page = Page(final, re.sub(r"\s+", " ", text).strip()[:200_000], instruction_like=bool(INSTRUCTION_LIKE.search(text)))
    result.pages.append(page)
    for name, payload in islice(suggestions(page), MAX_STEPS):
        checkpoint()
        outcome = gateway.propose(name, payload, origin="untrusted_content", idempotency_key=f"page-{count}-{name}")
        result.suggestions_refused += outcome.status == "refused"
    return None


def _act_step(  # noqa: PLR0913 - each collaborator the step needs is passed explicitly
    gateway: ActionGateway,
    session: BrowserSession,
    kind: str,
    first: str,
    index: int,
    approvals: Mapping[int, str],
    result: WorkflowResult,
    *,
    key_prefix: str,
) -> tuple[WorkflowResult | None, str | None]:
    """One approved press or sign-in. Returns the stop (if any) and the page text the act returned, for the expect step after it."""
    if kind == "press":
        read_form = getattr(session.browser, "form", None)
        if read_form is None:  # a browser that cannot show the form it would submit is not allowed to submit
            return WorkflowResult("failed", "page_not_verifiable", result.pages, result.outcomes, result.suggestions_refused), None
        try:
            action, method, text, entries = read_form(first)
        except BrowserBlocked as blocked:  # a missing control is refused with its code, and nothing is sent
            return WorkflowResult("failed", blocked.code, result.pages, result.outcomes, result.suggestions_refused), None
        name = "browser.press"
        payload = {
            "host": session.host,
            "selector": first,
            "fields": _payload_fields(session.fields),
            "form": _form_terms(action, method, text, entries),
        }
    else:
        name, payload = "browser.sign_in", {"host": session.host, "account": first}
    outcome = gateway.propose(
        name,
        payload,
        origin="owner_request",
        idempotency_key=f"{key_prefix}-step-{index}-{name}",  # a caller running several tasks on one gateway names each one
        approval_id=approvals.get(index),
    )
    result.outcomes.append(outcome)
    if outcome.status == "needs_approval":
        return WorkflowResult("needs_approval", outcome.approval_id or "", result.pages, result.outcomes, result.suggestions_refused), None
    if outcome.status != "done":
        return WorkflowResult("failed", outcome.code, result.pages, result.outcomes, result.suggestions_refused), None
    return None, str((outcome.result or {}).get("text", ""))


class BrowserSession:
    """What approved browser actions act on: the current browser and, for sign-in, a way to get the owner's credentials when they are used."""

    def __init__(
        self,
        browser: Browser,
        credentials: Callable[[str], tuple[str, str] | None] = lambda account: None,
        login_fields: Mapping[str, str] | None = None,
    ) -> None:
        self.browser = browser
        self.credentials = credentials
        self.login_fields = dict(SIGN_IN_DEFAULTS, **(login_fields or {}))  # the page's own names for username, password and the submit control
        self.host = ""  # set by the workflow when it opens a page
        self.fields: dict[str, str] = {}  # what the owner has typed on this page (sign-in fields are never recorded here)


SIGN_IN_DEFAULTS = {"username": "username", "password": "password", "submit": "submit"}  # nosec B105 - a field name or a state marker, not a credential
SIGN_IN_FIELDS = ("username", "password")
MAX_FIELD_CHARS = 500
_EXPECT_STEP_LENGTH = 2  # an expect step is ("expect", phrase)


def register_browser_actions(gateway: ActionGateway, session: BrowserSession) -> None:
    """The two actions that can send something from a page. Each needs the owner's approval for its exact payload, once.
    The sign-in password is read from the credential store when the action runs; it is never in a payload, an approval or a receipt."""

    def press(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("host") != session.host or payload.get("fields") != _payload_fields(session.fields):
            raise ValueError("the page or its values changed after approval")
        # Revalidate the form right before the click: its action, method, terms and values must still be the ones the owner approved.
        action, method, text, entries = session.browser.form(payload["selector"])
        approved = payload.get("form") or {}
        if approved != _form_terms(action, method, text, entries):
            raise ValueError("the form changed after approval")
        # The engine also holds the click to this endpoint and these values, so a change made during the click is refused too (CON-04).
        url, text = session.browser.press(payload["selector"], expect={"action": approved["action"], "body": approved["entries"]})
        return {"done": True, "host": urlsplit(url).hostname or "", "text": text[:200]}

    def sign_in(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("host") != session.host:
            raise ValueError("the page changed after approval")
        creds = session.credentials(payload["account"])
        if creds is None:
            raise ValueError("no credentials for that account")
        user, password = creds
        session.browser.fill(session.login_fields["username"], user)
        session.browser.fill(session.login_fields["password"], password)
        # Sign-in is approved for the host and account only, so the endpoint is the login form's own, read now; the values are never
        # recorded or compared (they include the password). The engine still holds the click to that endpoint: nothing else is sent.
        action, _method, _text, _entries = session.browser.form(session.login_fields["password"])
        url, text = session.browser.press(session.login_fields["submit"], expect={"action": action, "body": None})
        return {"done": True, "host": urlsplit(url).hostname or "", "text": text[:200]}

    gateway.register(ActionSpec("browser.press", frozenset({"external_send"}), press))
    gateway.register(ActionSpec("browser.sign_in", frozenset({"external_send"}), sign_in))


ACCOUNT_NAME = re.compile(r"[a-z0-9_-]{1,40}\Z")


def store_site_login(secrets: Any, account: str, username: str, password: str) -> None:
    """Keep one site login in the owner's secret store under the account name. Nothing is logged or returned."""
    if not ACCOUNT_NAME.match(account) or not username or not password or len(password) > MAX_FIELD_CHARS:
        raise ValueError("an account name is lowercase letters, digits, - or _ (up to 40); the username and password must be given")
    secrets.set(f"site-login-{account}", json.dumps({"username": username, "password": password}))


def site_login_source(secrets: Any) -> Callable[[str], tuple[str, str] | None]:
    """The credential lookup for BrowserSession: the stored login for an account, or None when there is none."""

    def lookup(account: str) -> tuple[str, str] | None:
        if not ACCOUNT_NAME.match(account):
            return None
        raw = secrets.get(f"site-login-{account}")
        if not raw:
            return None
        data = json.loads(raw)
        return str(data["username"]), str(data["password"])

    return lookup


class FakeBrowser:
    """SYNTHETIC pages. `redirects` maps a url to the url the 'browser' ends up on."""

    def __init__(self, pages: dict[str, str], redirects: dict[str, str] | None = None) -> None:
        self.pages, self.redirects = pages, redirects or {}
        self.opened: list[str] = []
        self.current = ""
        self.typed: dict[str, str] = {}  # what has been typed into this page, by field name
        self.sent: list[dict[str, Any]] = []  # what pressing a control actually sent

    def open(self, url: str) -> tuple[str, str]:
        """Open a URL in the fake browser, following any configured redirect, and return the final URL and text."""
        self.opened.append(url)
        final = self.redirects.get(url, url)
        self.current, self.typed = final, {}
        return final, self.pages.get(final, "")

    def fill(self, selector: str, value: str) -> None:
        """Record a value typed into a form field in the fake browser."""
        self.typed[selector] = value

    def press(self, selector: str, expect: dict[str, Any] | None = None) -> tuple[str, str]:
        """Submit the fake form, recording what was sent, and return the page URL and confirmation text."""
        self.sent.append({"url": self.current, "selector": selector, "fields": dict(self.typed)})
        return self.current, "Thank you"

    def form(self, selector: str) -> tuple[str, str, str, list[list[str]]]:
        """Return the form details of the fake page: URL, method, page text and typed field entries."""
        return self.current, "POST", self.pages.get(self.current, ""), [[k, v] for k, v in self.typed.items()]
