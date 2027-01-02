"""The browser worker process (see `browser_engine`): reads JSON lines on stdin, drives one isolated Chromium, answers on stdout. It imports nothing of the Core's state and receives no secret."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from . import sandbox
from .browser_engine import BrowserBlocked, PlaywrightBrowser


def confine(executable: str | None) -> str:
    """Linux: before any page is opened, allow only the interpreter, this package, the browser's own install and system data for reading, and the worker's
    temporary home and shared memory for writing. Chromium inherits it, so neither can read the Core's stores, keys or the owner's files.
    macOS has no qualified profile yet: the worker is a separate process with a scrubbed environment."""
    if not sys.platform.startswith("linux"):
        return "process_only"
    spec = find_spec("playwright")
    roots = [str(Path(__file__).resolve().parents[1]), os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), os.environ.get("XAUTHORITY", "")]
    if spec is not None and spec.origin is not None:
        roots.append(str(Path(spec.origin).resolve().parent))
    if executable:
        roots.append(str(Path(executable).resolve().parent))
    home = os.environ.get("HOME", "")
    if not home or Path(home).resolve() == Path("/"):
        raise sandbox.SandboxUnavailable("browser_home")
    return sandbox.install_filesystem_deny(
        read_roots=[*roots, "/proc", "/sys", "/opt/google", "/var/cache/fontconfig", "/var/lib/dbus"],
        write_roots=[home, "/dev/shm", "/proc/self", "/dev/pts"],  # noqa: S108 # nosec B108 - Chromium's shared memory, not a temporary file path
    )


def main(confinement: Callable[[str | None], str] | None = None) -> int:
    """Run the browser worker: read its settings from standard input, serve requests and return an exit code."""
    config = json.loads(sys.stdin.readline())
    mechanism = "unconfined"  # only a caller that passes no confinement function (tests) gets this; the shipped entry point always confines
    if confinement is not None:
        mechanism = confinement(config.get("executable"))  # a failure ends the worker before the browser starts
    engine = PlaywrightBrowser(
        config["hosts"],
        config["schemes"],
        config.get("executable"),
        bool(config.get("no_sandbox")),
        config.get("pins") or None,
        config.get("session_state"),
        config.get("port"),
        paths=config.get("paths"),
    )

    def state() -> dict[str, Any]:
        return engine.state()

    handlers: dict[str, Any] = {
        "ready": lambda: mechanism,  # the Core refuses a worker whose file confinement is not the one the platform qualifies
        "open": lambda url: list(engine.open(url)),
        "fill": engine.fill,
        "state": state,
        "press": lambda selector, expect=None: list(engine.press(selector, expect)),
        "form": lambda selector: list(engine.form(selector)),
        "close": lambda: None,
    }
    try:
        for line in sys.stdin:
            request = json.loads(line)
            try:
                result = handlers[request["op"]](*request["args"])
                reply: dict[str, Any] = {"id": request["id"], "ok": True, "result": result}
            except BrowserBlocked as blocked:
                reply = {"id": request["id"], "ok": False, "code": blocked.code}
            except Exception:  # noqa: BLE001  (a failure is a code; its text could carry page content)
                reply = {"id": request["id"], "ok": False, "code": "worker_error"}
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()
            if request["op"] == "close":
                break
    finally:
        engine.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(confine))  # the confinement is irreversible: applied to the worker process, never to a caller of `main`
