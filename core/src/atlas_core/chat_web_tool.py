"""The chat's `web_lookup` loop: the model may ask for one public lookup per round, the Core runs it through `chat_internet.web_lookup`
(personal-data filter first, then the owner's switch, then the existing public-only search), and the result goes back to the model as one line.

The model asks with one JSON line, `{"tool": "web_lookup", "args": {"query": "<plain topic or place>"}}`. The line is parsed strictly; anything
else is an ordinary answer. At most MAX_ROUNDS lookups per answer. A reply that still asks for the tool after the last round, or a call while the
owner's switch is off, is replaced by a plain refusal and never shown. Nothing here decides when to look something up: the model chooses.

The model is injected as `ask(lines) -> text`, and the search as `search(query) -> dict`, so this module imports no model runtime and no network code.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .chat_internet import OFF, SEARCHED, ChatInternetSwitch, web_lookup
from .errors import CoreError

TOOL_NAME = "web_lookup"
MAX_ROUNDS = 2  # lookups per answer; the model is asked again after each
MAX_RESULT_CHARS = 1200  # the text of one result the model is given, cut here
REFUSED_TEXT = "I could not look that up, so no answer was written."
_WORD = re.compile(r"[^\W_]+")
_COMMON = frozenset(
    ["a", "an", "and", "are", "at", "be", "by", "for", "from", "how", "in", "is", "it", "of", "on", "or", "the", "to", "what", "when", "where", "who"]
)
UNAVAILABLE = "unavailable"  # the search refused or failed: a closed status, never the provider's text
CLOSED_REFUSALS = ("forbidden", "invalid_request")  # the Core's own refusal codes passed on to the model as a status


@dataclass(frozen=True)
class Outcome:
    """The final text of one answer, how many lookups ran, the closed status of each, and the result line given to the model for each."""

    text: str
    rounds: int
    statuses: tuple[str, ...]
    lines: tuple[str, ...]


def _words(text: str) -> list[str]:
    return _WORD.findall(str(text).casefold())


def parse(text: str) -> str | None:
    """The query in the model's reply, or None when the reply is an answer. Any other tool name or shape is None."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != {"tool", "args"} or data["tool"] != TOOL_NAME:
        return None
    args = data["args"]
    if not isinstance(args, dict) or set(args) != {"query"} or not isinstance(args["query"], str):
        return None
    return args["query"]


def looks_like_call(text: str) -> bool:
    """Whether the reply is trying to call web_lookup, even if the call is malformed. Such a reply is never shown as an answer."""
    return TOOL_NAME in text and '"tool"' in text


def _result_text(result: dict[str, Any]) -> str:
    """The text of the fetched public page (its domain and text), one line, cut to MAX_RESULT_CHARS. No other field is passed on."""
    text = str(result.get("text") or "") if isinstance(result.get("text"), str) else ""
    domain = result.get("domain") if isinstance(result.get("domain"), str) else ""
    return f"{domain}: {' '.join(text.split())}"[:MAX_RESULT_CHARS] if text.strip() else ""


def run(query: str, switch: ChatInternetSwitch, search: Callable[[str], dict[str, Any]], personal_values: Iterable[str] = ()) -> tuple[str, str]:
    """One lookup. Returns (status, line). The personal-data filter runs inside web_lookup before anything leaves; a refusal is a closed status."""
    try:
        found = web_lookup(query, switch, search, personal_values=personal_values)
    except CoreError as refused:
        status = refused.code if refused.code in CLOSED_REFUSALS else UNAVAILABLE
        return status, f"web_lookup: {status}"
    if found["status"] == OFF:
        return OFF, f"web_lookup: {OFF}"
    if found["status"] != SEARCHED:
        return UNAVAILABLE, f"web_lookup: {UNAVAILABLE}"
    text = _result_text(found["result"]) if isinstance(found.get("result"), dict) else ""  # the public page the search returned
    if not text:
        return "no_result", "web_lookup: no_result"
    return SEARCHED, f"web_lookup: status={SEARCHED}; text={text}"


def answer(
    first: str,
    ask: Callable[[tuple[str, ...]], str],
    switch: ChatInternetSwitch,
    search: Callable[[str], dict[str, Any]],
    *,
    personal_values: Iterable[str] = (),
    question: str = "",
    private_text: Iterable[str] = (),
) -> Outcome:
    """Run the model's lookups. `first` is its first reply; `ask(lines)` asks the model again with the result lines so far.

    `private_text` is what the model has seen of the owner's (passages, saved facts, earlier answers). A query holding any of its words is refused
    unless the owner's `question` has that word too, so private words cannot be carried out, even when an instruction inside a mail asks for it.

    With the switch off the tool was never offered: a call in the reply is refused and nothing leaves the Core (the filter still runs first)."""
    values = tuple(personal_values)
    text = first
    private = {word for item in private_text for word in _words(item)} - set(_words(question)) - _COMMON
    lines: list[str] = []
    statuses: list[str] = []
    while len(statuses) < MAX_ROUNDS:
        query = parse(text)
        if query is None:
            break
        if private.intersection(_words(query)):
            status, line = "forbidden", "web_lookup: forbidden"
        else:
            status, line = run(query, switch, search, values)
        statuses.append(status)
        lines.append(line)
        if not switch.get():
            break  # not offered while the switch is off: refused below, not asked again
        text = ask(tuple(lines))
    if looks_like_call(text) or (statuses and not switch.get()):
        return Outcome(REFUSED_TEXT, len(statuses), tuple(statuses), tuple(lines))
    return Outcome(text, len(statuses), tuple(statuses), tuple(lines))


class _Off:
    """The switch when the Core has none: off, so no lookup is offered and none runs."""

    def get(self) -> bool:
        return False


def enabled_switch(switch: Any) -> Any:
    """The owner's switch object, or the off one when the Core has none."""
    return _Off() if switch is None else switch


def enabled(switch: Any) -> bool:
    """Whether web_lookup may be offered to the model now."""
    return bool(enabled_switch(switch).get())


def no_search(query: str) -> dict[str, Any]:
    """The search when the Core has none: nothing is searched."""
    raise CoreError("forbidden")


__all__ = ["MAX_ROUNDS", "REFUSED_TEXT", "TOOL_NAME", "Outcome", "answer", "enabled", "enabled_switch", "looks_like_call", "no_search", "parse", "run"]
