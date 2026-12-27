"""The Apple Mail connector bridge, built to the connector profile (docs/CONNECTOR_PROFILE.md).

It serves on 127.0.0.1 with a bearer token:
  GET /atlas/v1/ping                         -> {"ok": true}
  GET /atlas/v1/read/search?q=...&sort=date|sender|subject&desc=1|0
        &since=YYYY-MM-DD&until=YYYY-MM-DD&sender=...&attachments=1
                                             -> the mail_search result (hits, total, truncated, not_searched)
  any POST, and any other path               -> 404 (there are no actions: nothing is sent, moved, drafted or deleted)

The messages come from a callable the owner's grant supplies; this module never opens a mailbox itself. Attachment text
is kept only in the encrypted index (mail_search.AttachmentIndex). Error text from the mailbox is never returned: a failure
is a code only.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from http.server import ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

from . import mail_search
from .loopback_bridge import handler_for

Messages = Callable[[], list[dict[str, Any]]]


def _first(params: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    values = params.get(key) or []
    return values[0] if values else default


class MailBridge:
    """Local HTTP bridge that serves mail search results from the message store and index."""

    def __init__(self, messages: Messages, index: mail_search.AttachmentIndex | None, port: int = 0) -> None:
        self.messages = messages
        self.index = index
        self.token = secrets.token_urlsafe(24)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        """Start serving the bridge on its background thread."""
        self._thread.start()

    def stop(self) -> None:
        """Shut down the HTTP server and release its socket."""
        self._server.shutdown()
        self._server.server_close()

    def search(self, params: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        """Run a mail search from the query parameters and return an HTTP status with the result body."""
        query = _first(params, "q", "") or ""
        sort = _first(params, "sort", "date") or "date"
        descending = _first(params, "desc", "1") != "0"
        filters = mail_search.Filters(
            since=_first(params, "since"),
            until=_first(params, "until"),
            sender=_first(params, "sender"),
            with_attachments=_first(params, "attachments", "0") == "1",
        )
        try:
            messages = self.messages()
            result = mail_search.run(messages, query, self.index, sort=sort, descending=descending, filters=filters)
        except mail_search.MailSearchError as error:
            return 400, {"error": error.code}
        except OSError:
            return 503, {"error": "mail_unavailable"}
        return 200, result


def _handler(bridge: MailBridge):
    return handler_for(
        lambda: bridge.token,
        {
            "/atlas/v1/ping": lambda q: (200, {"ok": True}),
            "/atlas/v1/read/search": lambda q: bridge.search(parse_qs(q, max_num_fields=20)),
        },
    )
