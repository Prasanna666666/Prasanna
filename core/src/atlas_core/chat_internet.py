"""The owner's "Internet for answers" switch for the chat: a third, owner-set condition on top of the two existing public-search gates.

The switch is off by default and is saved in the Core's own owner settings file. With the switch off, the chat makes no outside request, not even
for a weather question. With it on, a question that needs an outside fact may run the existing public search once. That search is
`TaskService.public_only_search`, which still checks the research gate (the owner's public-research setting) and the egress gateway's
privacy guard. This module never bypasses or weakens either gate.

Only the place or topic named in the question leaves the Core: the owner's data, the chat history and the task context never do. The search
is injected, so this module imports no network code.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .errors import CoreError
from .identity import write_durably

SWITCH_FILE = "chat-internet.json"  # under the data folder: the JSON boolean true or false, nothing else
MIN_NEEDLE = 3  # a private word shorter than this is too common to look for
MAX_QUERY_CHARS = 200
OFF, SEARCHED = "off", "searched"  # the closed statuses of one model web lookup
WEB_LOOKUP_TOOL = {
    "name": "web_lookup",
    "description": "Look up a public fact on the web. Sends only the query text. Available only when the owner has turned on Internet for answers.",
    "parameters": {"query": "string, the public topic or place to look up"},
}


class ChatInternetSwitch:
    """The owner's switch, saved durably. A damaged or missing file means off; a write that is not confirmed leaves the old value."""

    def __init__(self, path: Path) -> None:
        self._path, self._lock, self._on = path, threading.RLock(), False
        try:
            self._on = json.loads(path.read_text(encoding="utf-8")) is True
        except (OSError, ValueError):
            self._on = False  # missing or damaged state never turns outside answers on

    def get(self) -> bool:
        """Whether the owner has turned Internet for answers on."""
        with self._lock:
            return self._on

    def set(self, value: Any) -> bool:
        """Save the owner's choice, then return it. Anything but a JSON boolean is refused and nothing changes."""
        if not isinstance(value, bool):
            raise CoreError("invalid_request")
        with self._lock:
            try:
                write_durably(self._path, json.dumps(value) + "\n")
            except OSError:
                raise CoreError("internal_error") from None
            self._on = value
            return self._on


_PLAIN_QUERY = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ .,'-])*$")  # letters, spaces and . , ' - only: no digits (amounts, dates, numbers), no @ or symbols


def personal_data_refusal(query: str, personal_values: Iterable[str] = ()) -> str | None:
    """The outbound personal-data filter for a model web query: None when it may leave, else the closed reason it is refused.

    Only a plain topic or place may leave: letters and simple punctuation, no digits, no email-like or symbol text, and no owner value
    (a name, an address, a record's text or an amount the owner has) in any case or spacing."""
    if not _PLAIN_QUERY.fullmatch(query):
        return "not_plain_topic"
    folded = " ".join(query.casefold().split())
    for value in personal_values:
        needle = " ".join(str(value).casefold().split())
        if len(needle) >= MIN_NEEDLE and needle in folded:
            return "owner_value"
    return None


def web_lookup(
    query: Any,
    switch: ChatInternetSwitch,
    search: Callable[[str], dict[str, Any]],
    *,
    personal_values: Iterable[str] = (),
) -> dict[str, Any]:
    """The model's own `web_lookup` call. The personal-data filter runs first, switch on or off. Off: `{"status": "off"}` and `search` is never called.

    The model chooses the query. Code checks it is a plain topic (`personal_data_refusal`), so no owner record, name, address or amount leaves;
    a refused query makes no request and raises CoreError("forbidden"). `search` is the existing public-only search
    (`TaskService.public_only_search`), which keeps the research gate and the egress guard. A refusal from it propagates as a CoreError."""
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
        raise CoreError("invalid_request")
    query = query.strip()
    if personal_data_refusal(query, personal_values) is not None:  # the filter runs on every query, switch on or off
        raise CoreError("forbidden")
    if not switch.get():
        return {"status": OFF}
    return {"status": SEARCHED, "result": search(query)}
