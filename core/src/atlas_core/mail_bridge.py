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

import hmac
import json
import secrets
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import mail_search

Messages = Callable[[], list[dict[str, Any]]]


class MailBridge:
    def __init__(self, messages: Messages, index: mail_search.AttachmentIndex | None, port: int = 0) -> None:
        self.messages = messages
        self.index = index
        self.token = secrets.token_urlsafe(24)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def search(self, params: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        query = (params.get("q") or [""])[0]
        sort = (params.get("sort") or ["date"])[0]
        descending = (params.get("desc") or ["1"])[0] != "0"
        filters = mail_search.Filters(
            since=(params.get("since") or [None])[0],
            until=(params.get("until") or [None])[0],
            sender=(params.get("sender") or [None])[0],
            with_attachments=(params.get("attachments") or ["0"])[0] == "1",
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
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # message text and queries are never logged
            return

        def _send(self, status: int, data: dict) -> None:
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self) -> bool:
            header = self.headers.get("Authorization", "")
            return header.startswith("Bearer ") and hmac.compare_digest(header[7:], bridge.token)

        def do_GET(self) -> None:
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            parts = urlsplit(self.path)
            if parts.path == "/atlas/v1/ping":
                return self._send(200, {"ok": True})
            if parts.path == "/atlas/v1/read/search":
                status, body = bridge.search(parse_qs(parts.query, max_num_fields=20))
                return self._send(status, body)
            return self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            return self._send(404, {"error": "no_actions"})

    return Handler
