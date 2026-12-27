"""A local bridge that lets Atlas's connector hub read the names, sizes and dates of files in one folder the owner chose.

It speaks the connector profile (docs/CONNECTOR_PROFILE.md) on 127.0.0.1 only, with a bearer token:
  GET /atlas/v1/ping            -> {"ok": true}
  GET /atlas/v1/read/files      -> {"files": [{"name", "size", "modified"}]}   (names and metadata only, no contents)
  any other request             -> 404 (there are no actions: writes are refused)
Hidden files and folders, symbolic links and anything outside the folder are never listed.
"""

from __future__ import annotations

import os
import secrets
import threading
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .loopback_bridge import handler_for

MAX_FILES = 5000  # a listing stops here and says so, rather than running on


class LocalFilesBridge:
    """Local HTTP bridge that serves files from a folder to the local app."""

    def __init__(self, folder: Path, port: int = 0) -> None:
        self.folder = folder.resolve()
        self.token = secrets.token_urlsafe(24)
        handler = _handler(self)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        """Start the bridge's server thread."""
        self._thread.start()

    def stop(self) -> None:
        """Stop the bridge server and close it."""
        self._server.shutdown()
        self._server.server_close()

    def listing(self) -> dict:
        """Names, sizes and dates under the folder. os.walk does not descend into symlinked folders (Python 3.11 and 3.12
        follow them under rglob), and hidden folders and files and symlinks are skipped, so nothing outside is listed."""
        files: list[dict[str, Any]] = []
        truncated = False
        for current, folders, names in os.walk(self.folder, followlinks=False):
            folders[:] = sorted(d for d in folders if not d.startswith(".") and not (Path(current) / d).is_symlink())
            for name in sorted(names):
                path = Path(current) / name
                if name.startswith(".") or path.is_symlink() or not path.is_file():
                    continue
                if len(files) >= MAX_FILES:
                    truncated = True
                    return {"files": files, "truncated": truncated}
                stat = path.stat()
                files.append(
                    {
                        "name": path.relative_to(self.folder).as_posix(),
                        "size": stat.st_size,
                        "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec="seconds"),
                    }
                )
        return {"files": files, "truncated": truncated}


def _handler(bridge: LocalFilesBridge):
    return handler_for(
        lambda: bridge.token,
        {"/atlas/v1/ping": lambda q: (200, {"ok": True}), "/atlas/v1/read/files": lambda q: (200, bridge.listing())},
    )
