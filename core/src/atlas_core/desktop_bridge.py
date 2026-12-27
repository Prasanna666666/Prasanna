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

import re
import secrets
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import threading
import time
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
    """Error raised by the desktop bridge, carrying a code that names the failure."""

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


MAX_SESSION_SECONDS = 3600
MAX_SESSION_WINDOWS = 10
MAX_SESSION_NAME_CHARS = 200
MAX_SESSION_STEPS = 20
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class DesktopSession:
    """DSK-01: the owner's bounded session. Off until the owner enables it for chosen windows; it reads only those windows, shows its state,
    stops on request and expires after its time limit. Nothing is read while it is off or expired (no background capture)."""

    def __init__(self, lister: Callable[[], list[dict[str, str]]], clock: Callable[[], float] = time.monotonic) -> None:
        self._lister = lister
        self._clock = clock
        self._chosen: list[tuple[str, str]] = []
        self._until = 0.0
        self._expired = False
        self._paused = False
        self._steps: list[dict[str, str]] = []
        self._lock = threading.RLock()  # the owner's API thread and a step's check may run at once

    def enable(self, windows: list[dict[str, str]], ttl: float = 300.0) -> None:
        """Turn the session on for the chosen app windows only, for at most `ttl` seconds. A new session starts an empty step log."""
        with self._lock:
            self._enable(windows, ttl)

    def _enable(self, windows: list[dict[str, str]], ttl: float) -> None:
        self._expired = False
        self._paused = False
        self._steps = []
        if not windows or len(windows) > MAX_SESSION_WINDOWS:
            raise ValueError("choose one to ten windows")
        if not 0 < ttl <= MAX_SESSION_SECONDS:
            raise ValueError("the session time limit must be between 1 second and one hour")
        chosen = []
        for item in windows:
            app, window = str(item.get("app", "")), str(item.get("window", ""))
            if not app.strip() or not window.strip() or len(app) > MAX_SESSION_NAME_CHARS or len(window) > MAX_SESSION_NAME_CHARS:
                raise ValueError("each window needs an app name and a window title")
            chosen.append((app, window))
        self._chosen = chosen
        self._until = self._clock() + ttl

    def stop(self) -> None:
        """Stop the desktop session under the lock."""
        with self._lock:
            self._chosen = []
            self._until = 0.0
            self._expired = False
            self._paused = False

    def pause(self) -> None:
        """Return control to the owner for now: no reads and no desktop steps until `resume`. The chosen windows and the time limit are kept,
        so the deadline still applies while paused. Nothing happens when the session is not on."""
        with self._lock:
            if self._state() == "on":
                self._paused = True

    def resume(self) -> None:
        """Turn a paused session back on for the same chosen windows, if its time limit has not run out."""
        with self._lock:
            if self._state() == "paused":
                self._paused = False

    def _state(self) -> str:
        if self._chosen and self._clock() >= self._until:
            self._chosen = []
            self._expired = True
        if self._expired:
            return "expired"
        if not self._chosen:
            return "off"
        return "paused" if self._paused else "on"

    def record_step(self, action: str, app: str, window: str, outcome: str) -> None:
        """Show the owner what a desktop step did: the action, its window and the outcome code (`done` or the reason it did not run).
        Typed text is never logged, only its length, so the log cannot leak what was typed."""
        # A step's names come from its approved payload, which may hold a line break; the log keeps them within the contract's name bound.
        app, window = (CONTROL_CHARS.sub(" ", name)[:MAX_SESSION_NAME_CHARS] for name in (app, window))
        with self._lock:
            self._steps = [*self._steps, {"action": action, "app": app, "window": window, "outcome": outcome}][-MAX_SESSION_STEPS:]

    def status(self) -> dict:
        """Return the status of the desktop session under the lock."""
        with self._lock:
            state = self._state()
            remaining = max(0, int(self._until - self._clock())) if state in ("on", "paused") else 0
            return {
                "state": state,
                "expires_in": remaining,
                "chosen": [{"app": a, "window": w} for a, w in self._chosen],
                "steps": list(self._steps),
            }

    def allows(self, app: str, window: str) -> bool:
        """Whether the session is on and this app window is one the owner chose. Used before any desktop step."""
        with self._lock:
            return self._state() == "on" and (app, window) in self._chosen

    def windows(self) -> dict:
        """The chosen windows that are open now. Nothing is listed while the session is off or expired."""
        state = self.status()
        if state["state"] != "on":
            return {"windows": [], "truncated": False, **state}
        try:
            rows = self._lister()
        except DesktopError as error:
            return {"windows": [], "truncated": False, "error": error.code, **state}
        with self._lock:
            chosen = set(self._chosen)
        shown = [{"app": r["app"], "title": r["title"]} for r in rows if (r.get("app"), r.get("title")) in chosen]
        return {"windows": shown[:MAX_WINDOWS], "truncated": len(shown) > MAX_WINDOWS, **state}


WINDOW_NAME = re.compile(r"^[^\x00-\x1f\x7f]{1,200}$")  # the same bound the API 1.1 contract puts on an app or window name


class DesktopPort:
    """DSK-01: what the owner's API routes call. The owner lists the open windows (titles only, on request, nothing kept), then
    enables the session for chosen windows, reads its visible state, or stops it. It never reads window contents."""

    def __init__(self, session: DesktopSession, lister: Callable[[], list[dict[str, str]]] = mac_windows) -> None:
        self.session = session
        self.lister = lister

    def status(self) -> dict:
        """Return the status of the desktop session."""
        return self.session.status()

    def enable(self, windows: list[dict[str, str]], ttl_seconds: float) -> dict:
        """Enable the desktop session for the given windows for a time to live, and return its status."""
        self.session.enable(windows, ttl=float(ttl_seconds))
        return self.session.status()

    def stop(self) -> dict:
        """Stop the desktop session and return its status."""
        self.session.stop()
        return self.session.status()

    def pause(self) -> dict:
        """DSK-02: return control to the owner for now; the chosen windows and the time limit are kept."""
        self.session.pause()
        return self.session.status()

    def resume(self) -> dict:
        """Resume the desktop session and return its status."""
        self.session.resume()
        return self.session.status()

    def open_windows(self) -> dict:
        """The open app windows, for the owner to choose from. A title that does not fit the contract is left out, not shown."""
        try:
            rows = self.lister()
        except DesktopError as error:
            return {"windows": [], "truncated": False, "error": error.code}
        shown = [{"app": r["app"], "title": r["title"]} for r in rows if WINDOW_NAME.match(r.get("app", "")) and WINDOW_NAME.match(r.get("title", ""))]
        return {"windows": shown[:MAX_WINDOWS], "truncated": len(shown) > MAX_WINDOWS}


class DesktopBridge:
    """Local HTTP bridge that gives the desktop session its control surface."""

    def __init__(
        self,
        lister: Callable[[], list[dict[str, str]]] = mac_windows,
        port: int = 0,
        session: DesktopSession | None = None,
    ) -> None:
        self.lister = lister
        self.session = session  # when set, the window list is only what the owner's session allows
        self.token = secrets.token_urlsafe(24)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        """Start the bridge's server thread."""
        self._thread.start()

    def stop(self) -> None:
        """Stop the bridge server and close it."""
        self._server.shutdown()
        self._server.server_close()

    def windows(self) -> dict:
        """Return the windows of the current desktop session, or an empty result when none is active."""
        if self.session is not None:
            return self.session.windows()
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
