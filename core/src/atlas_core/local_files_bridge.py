"""A local bridge that lets Atlas's connector hub read the names, sizes and dates of files in one folder the owner chose.

It speaks the connector profile (docs/CONNECTOR_PROFILE.md) on 127.0.0.1 only, with a bearer token:
  GET /atlas/v1/ping            -> {"ok": true}
  GET /atlas/v1/read/files      -> {"files": [{"name", "size", "modified"}]}   (names and metadata only, no contents)
  any other request             -> 404 (there are no actions: writes are refused)
Hidden files and folders, symbolic links and anything outside the folder are never listed.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_FILES = 5000  # a listing stops here and says so, rather than running on


class LocalFilesBridge:
    def __init__(self, folder: Path, port: int = 0) -> None:
        self.folder = folder.resolve()
        self.token = secrets.token_urlsafe(24)
        handler = _handler(self)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def listing(self) -> dict:
        files, truncated = [], False
        for path in sorted(self.folder.rglob("*")):
            relative = path.relative_to(self.folder)
            if any(part.startswith(".") for part in relative.parts) or path.is_symlink() or not path.is_file():
                continue
            if len(files) >= MAX_FILES:
                truncated = True
                break
            stat = path.stat()
            files.append(
                {
                    "name": relative.as_posix(),
                    "size": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec="seconds"),
                }
            )
        return {"files": files, "truncated": truncated}


def _handler(bridge: LocalFilesBridge):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # nothing about files is logged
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
            if self.path == "/atlas/v1/ping":
                return self._send(200, {"ok": True})
            if self.path == "/atlas/v1/read/files":
                return self._send(200, bridge.listing())
            return self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            return self._send(404, {"error": "no_actions"})

    return Handler
