"""Browser and app workflows (Stage 6; PRD 4.5): the owner's steps are followed, page content is data.

A workflow is a list of steps the OWNER (or the owner's policy) wrote. The only step that exists is `open`: open an allowed page and read it. There is deliberately NO fill and NO press: a click or a form submission can send,
buy, book, delete or unlock something, and every such change must be a typed, payload-bound Action Gateway action with its approval; none is built, so asking for one is refused (`interaction_not_available`) and the browser is never touched. What a page says is returned as UNTRUSTED text with its provenance; any instruction in it is flagged and never obeyed, and anything the page "asks for" can only be proposed with the
origin `untrusted_content`, which the gateway refuses outright. Destinations are public https hosts the owner has allowed; a redirect to anywhere else ends the workflow.

The real engine (a local Playwright adapter, or the narrowest macOS automation API) is a separate, isolated, platform-dependent seam that is not built here: `Browser` is that seam, and `FakeBrowser` serves
synthetic pages.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, Protocol
from urllib.parse import urlsplit

from .actions import ActionGateway, Outcome
from .egress import INSTRUCTION_LIKE

MAX_STEPS = 40
MAX_BROWSER_URL_LENGTH = 4096
OPEN_STEP_FIELDS = 2


class Browser(Protocol):
    def open(self, url: str) -> tuple[str, str]:
        """Returns the final URL (after redirects) and the page's visible text."""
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


def _validate_workflow(
    steps: Iterable[tuple[str, ...]],
    allowed_hosts: frozenset[str],
    is_public: Callable[[str], bool],
) -> tuple[list[tuple[str, str]], WorkflowResult | None]:
    selected = list(islice(steps, MAX_STEPS + 1))
    if len(selected) > MAX_STEPS:
        return [], WorkflowResult("failed", "too_many_steps")
    if not selected:
        return [], WorkflowResult("failed", "unknown_step")
    checked: list[tuple[str, str]] = []
    for step in selected:
        if step and step[0] in ("fill", "press"):
            return [], WorkflowResult("failed", "interaction_not_available")
        if len(step) != OPEN_STEP_FIELDS or step[0] != "open" or not isinstance(step[1], str):
            return [], WorkflowResult("failed", "unknown_step")
        host = _browser_host(step[1], allowed_hosts, is_public)
        if host is None:
            return [], WorkflowResult("blocked", "destination_not_allowed")
        checked.append((step[1], host))
    return checked, None


def run_browser_workflow(
    browser: Browser,
    steps: Iterable[tuple[str, ...]],
    *,
    allowed_hosts: frozenset[str],
    gateway: ActionGateway,
    is_public: Callable[[str], bool] = lambda host: True,
    suggestions: Callable[[Page], list[tuple[str, dict[str, Any]]]] = lambda page: [],
    checkpoint: Callable[[], None] = lambda: None,
) -> WorkflowResult:
    """Steps: ("open", url). Any other step is refused. `suggestions` is whatever turns a page into proposed actions
    (a model, a parser): every one of them is proposed as untrusted content and therefore refused."""
    checkpoint()
    checked, refused = _validate_workflow(steps, allowed_hosts, is_public)
    if refused is not None:
        return refused
    result = WorkflowResult("completed")
    for count, (url, host) in enumerate(checked, start=1):
        checkpoint()
        final, text = browser.open(url)
        checkpoint()
        if _browser_host(final, frozenset({host}), is_public) is None:
            return WorkflowResult("blocked", "redirected_off_allow_list", result.pages, result.outcomes, result.suggestions_refused)
        page = Page(final, re.sub(r"\s+", " ", text).strip()[:200_000], instruction_like=bool(INSTRUCTION_LIKE.search(text)))
        result.pages.append(page)
        for name, payload in islice(suggestions(page), MAX_STEPS):
            checkpoint()
            outcome = gateway.propose(name, payload, origin="untrusted_content", idempotency_key=f"page-{count}-{name}")
            result.suggestions_refused += outcome.status == "refused"
    checkpoint()
    return result


class FakeBrowser:
    """SYNTHETIC pages. `redirects` maps a url to the url the 'browser' ends up on."""

    def __init__(self, pages: dict[str, str], redirects: dict[str, str] | None = None) -> None:
        self.pages, self.redirects = pages, redirects or {}
        self.opened: list[str] = []

    def open(self, url: str) -> tuple[str, str]:
        self.opened.append(url)
        final = self.redirects.get(url, url)
        return final, self.pages.get(final, "")
