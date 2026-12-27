"""The shared request handler for the loopback connector bridges (folder, windows, mail).

Every bridge: a bearer token checked on each request, JSON replies, GET routes only, and every POST refused. The handler does
not open a socket; each bridge creates its own loopback server. Nothing here logs request content.
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

Route = Callable[[str], tuple[int, dict]]  # takes the query string, returns (status, JSON body)
REQUEST_TIMEOUT_SECONDS = 30  # R2: an idle connection to a bridge is closed after this


def handler_for(token: Callable[[], str], routes: dict[str, Route]) -> type[BaseHTTPRequestHandler]:
    """Build a request handler class that checks the bearer token and serves the given routes."""

    class Handler(BaseHTTPRequestHandler):
        timeout = REQUEST_TIMEOUT_SECONDS  # applies to the socket of every bridge (desktop, mail, local files)

        def log_message(self, *args):  # request paths, queries and file or mail content are never logged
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
            # Headers arrive as latin-1 text. Compare bytes: compare_digest raises TypeError on a non-ASCII str, which must be a refusal, not a crash.
            return header.startswith("Bearer ") and hmac.compare_digest(header[7:].encode("utf-8", "surrogatepass"), token().encode("utf-8", "surrogatepass"))

        def do_GET(self) -> None:
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            parts = urlsplit(self.path)
            route = routes.get(parts.path)
            if route is None:
                return self._send(404, {"error": "not_found"})
            status, body = route(parts.query)
            return self._send(status, body)

        def do_POST(self) -> None:
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            return self._send(404, {"error": "no_actions"})

    return Handler
