"""A local, read-only bridge that lets Atlas's connector hub see which apps and windows are open on this Mac.

It speaks the connector profile (docs/CONNECTOR_PROFILE.md) on 127.0.0.1 only, with a bearer token:
  GET /atlas/v1/ping              -> {"ok": true}
  GET /atlas/v1/read/windows      -> {"windows": [{"app", "title"}], "truncated": bool}
  any other request               -> 404; POST -> 404 (there are no actions)

It reads the app name and window title only. It never reads what is inside a window, and it never clicks, types or
changes anything. Clicking and typing are not part of this bridge and need their own owner-approved design.
The Mac query uses System Events through `osascript` with a fixed script. It needs the owner's permission on macOS (Accessibility or
Automation): that prompt has not been verified on the owner's Mac. Where osascript is missing the bridge says so and lists nothing."""

from __future__ import annotations

import secrets
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import threading
from collections.abc import Callable
from http.server import ThreadingHTTPServer

from .loopback_bridge import handler_for

MAX_WINDOWS = 500
QUERY_TIMEOUT = 10.0
# Fixed script: no owner or web content is ever put into it. Each line is "app<TAB>window title".
MAC_SCRIPT = """
set out to ""
tell application "System Events"
  repeat with p in (every process whose visible is true)
    set appName to name of p
    repeat with w in (windows of p)
      try
        set out to out & appName & tab & (name of w) & linefeed
      end try
    end repeat
  end repeat
end tell
return out
"""


class DesktopError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def mac_windows() -> list[dict[str, str]]:
    """The apps and window titles on this Mac, through the fixed System Events script. Raises DesktopError with a code."""
    try:
        done = subprocess.run(["osascript", "-e", MAC_SCRIPT], capture_output=True, text=True, timeout=QUERY_TIMEOUT, check=False)  # noqa: S603, S607 - fixed script, no owner or web input  # nosec B603 B607 - a fixed system tool name and fixed argument list, run without a shell
    except FileNotFoundError:
        raise DesktopError("not_on_a_mac") from None
    except subprocess.TimeoutExpired:
        raise DesktopError("query_timed_out") from None
    if done.returncode != 0:
        raise DesktopError("permission_needed")  # a denied or missing macOS permission, or a failed query; the text is never returned
    rows = []
    for line in done.stdout.splitlines():
        app, _, title = line.partition("\t")
        if app:
            rows.append({"app": app, "title": title})
    return rows


class DesktopBridge:
    def __init__(self, lister: Callable[[], list[dict[str, str]]] = mac_windows, port: int = 0) -> None:
        self.lister = lister
        self.token = secrets.token_urlsafe(24)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def windows(self) -> dict:
        try:
            rows = self.lister()
        except DesktopError as error:
            return {"windows": [], "truncated": False, "error": error.code}
        truncated = len(rows) > MAX_WINDOWS
        return {"windows": rows[:MAX_WINDOWS], "truncated": truncated}


def _handler(bridge: DesktopBridge):
    return handler_for(
        lambda: bridge.token,
        {"/atlas/v1/ping": lambda q: (200, {"ok": True}), "/atlas/v1/read/windows": lambda q: (200, bridge.windows())},
    )
