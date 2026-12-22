"""The real browser engine behind the `Browser` seam (Stage 6; TARGET_ARCHITECTURE 20): a local Playwright Chromium in its OWN process, with nothing of the Core's.

* **Isolated.** `WorkerBrowser` starts `python -m atlas_core.browser_worker` with a scrubbed environment (only the variables in SAFE_ENV: no Keychain item, key, token or Core data path; HOME is passed only because Chromium needs it), talks to it over a pipe in JSON lines, bounds every
  call with a timeout and kills the worker if it does not answer. The worker holds no Core state and no secret; a fresh, empty browser context is made for every worker and nothing is persisted (no profile, no
  cookies kept, no downloads).
* **Narrow.** Every request the page makes (the page itself, redirects, images, scripts, frames) is checked against the allowed hosts and schemes and aborted otherwise, so a page cannot pull in or send anything
  to a place the owner did not allow; a page that ends up off the allow-list is not read.
* **Data, not instructions.** The engine returns the visible text of a page; what the page says is the workflow's untrusted data and never an instruction (`browser.py`).

The owner's allowed hosts and the steps come from the caller; this module decides nothing about policy except refusing everything outside what it was given.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

CALL_TIMEOUT = 45.0
PAGE_TIMEOUT_MS = 20_000
MAX_TEXT = 200_000
MAX_REDIRECTS = 5
FETCH_TIMEOUT = 20.0
MAX_REPLY = 20_000_000
REDIRECTS = frozenset({301, 302, 303, 307, 308})
SAFE_ENV = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "PLAYWRIGHT_BROWSERS_PATH",
)  # PYTHONPATH and HOME are never copied from the caller: the worker gets its own empty home and package location below  # all the worker is told; nothing else of this process's environment reaches it


class BrowserBlocked(Exception):
    """A step the engine refused or could not do. Carries a code, never page content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


CONTROL_TIMEOUT_MS = 5000
STATIC_LOADS = frozenset({"script", "stylesheet", "image", "font", "media"})  # resource types a page needs to render; never a send


def pinned_fetch(url: str, ip: str, method: str, headers: dict[str, str], body: bytes | None) -> tuple[int, dict[str, str], bytes]:
    """One request made by THIS process to the address the Core already checked: no DNS lookup happens here, and for https the server's certificate is verified against the host's own name. The reply is
    bounded and never decoded (the browser does that); a redirect is returned as the 3xx it is."""
    parts = urlsplit(url)
    https = parts.scheme == "https"
    port = parts.port or (443 if https else 80)
    raw = socket.create_connection((ip, port), timeout=FETCH_TIMEOUT)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=parts.hostname) if https else raw
    connection = http.client.HTTPConnection(parts.hostname or "", port, timeout=FETCH_TIMEOUT)
    connection.sock = sock
    try:
        forwarded = {k: v for k, v in headers.items() if k.lower() not in ("host", "accept-encoding", "connection", "content-length")}
        connection.request(
            method,
            (parts.path or "/") + (f"?{parts.query}" if parts.query else ""),
            body=body,
            headers={**forwarded, "Host": parts.netloc, "Accept-Encoding": "identity"},
        )
        reply = connection.getresponse()
        data = reply.read(MAX_REPLY + 1)
        if len(data) > MAX_REPLY:
            raise OSError("reply_too_large")
        return (
            reply.status,
            {k: v for k, v in reply.getheaders() if k.lower() not in ("transfer-encoding", "connection", "content-length", "content-encoding")},
            data,
        )
    finally:
        connection.close()


from .url_policy import allowed  # noqa: E402  (re-exported: the one URL check)


class PlaywrightBrowser:
    """The engine itself. Run inside the worker process, not in the Core."""

    def __init__(
        self,
        hosts: Iterable[str],
        schemes: Iterable[str] = ("https",),
        executable: str | None = None,
        no_sandbox: bool = False,
        pins: dict[str, str] | None = None,
        session_state: dict[str, Any] | None = None,
    ) -> None:
        from playwright.sync_api import sync_playwright

        self.hosts, self.schemes = frozenset(hosts), frozenset(schemes)
        self.blocked = 0
        self.final: str | None = None
        self._sending = False  # true only while an approved press is running
        self._opening = False  # true only while the owner's own open() navigation runs
        self._page: Any = None
        self._pw = sync_playwright().start()
        args = ["--no-sandbox"] if no_sandbox else []
        self.pins = dict(pins or {})  # host -> the public address the Core checked: connections go to that address and nowhere else
        self._browser = self._pw.chromium.launch(headless=True, executable_path=executable, args=args)
        state_arg: Any = session_state  # a storage_state dict from the owner's encrypted pass, or None
        self._context = self._browser.new_context(
            accept_downloads=False, service_workers="block", permissions=[], java_script_enabled=True, storage_state=state_arg
        )
        self._context.route("**/*", self._gate)
        self._fresh_page()

    def _fresh_page(self) -> None:
        with contextlib.suppress(Exception):
            if getattr(self, "_page", None) is not None:
                self._page.close()
        self._page = self._context.new_page()
        self._page.set_default_timeout(PAGE_TIMEOUT_MS)

    def _gate(self, route: Any) -> None:
        """Every request is judged here, and every redirect hop is followed HERE (never by the browser, which would follow it unseen): each hop must be on the allow-list before anything is requested from it."""
        url = route.request.url
        if route.request.method not in ("GET", "HEAD") and not self._approved_send(route.request):
            # a page can read and nothing more: no form post, no script request that changes anything, even on an allowed host.
            # The one exception is the page navigation that an APPROVED press starts (see `press`), still checked host by host.
            self.blocked += 1
            route.abort()
            return
        if self._leaves_with_data(route.request):
            # R8-P1-3 (UC-L28): a GET whose query string carries data (a page's /send?text=...) is an outbound send, not a read.
            self.blocked += 1
            route.abort()
            return
        try:
            for _hop in range(MAX_REDIRECTS + 1):
                if not allowed(url, self.hosts, self.schemes):
                    raise BrowserBlocked("destination_not_allowed")
                status, headers, body = self._fetch(route, url)
                location = next((v for k, v in headers.items() if k.lower() == "location"), None)
                if status in REDIRECTS and location:
                    url = urljoin(url, location)
                    continue
                if route.request.is_navigation_request() and route.request.frame == self._page.main_frame:
                    self.final = url  # where the page really ended up, after the hops that were allowed
                route.fulfill(status=status, headers=headers, body=body)
                return
            raise BrowserBlocked("too_many_redirects")
        except Exception:  # noqa: BLE001  (a refusal or a failure: the request is dropped, nothing is returned)
            self.blocked += 1
            route.abort()

    def _leaves_with_data(self, request: Any) -> bool:
        """A GET or HEAD with a query string may carry data out. Allowed only for the owner's own open or approved press (the main-frame navigation, and nothing the page's scripts start during it),
        and for same-host static resources the page needs (cache-busted scripts, styles, images, fonts, media)."""
        if not urlsplit(request.url).query:
            return False
        if request.is_navigation_request() and request.frame == self._page.main_frame:
            return not (self._sending or self._opening)
        page_host = urlsplit(self._page.main_frame.url or "").hostname
        same_host = urlsplit(request.url).hostname == page_host
        return not (same_host and request.resource_type in STATIC_LOADS)

    def _fetch(self, route: Any, url: str) -> tuple[int, dict[str, str], bytes]:
        """With pins, this process connects to the checked address itself (nothing resolves the name again); without, Playwright makes the request."""
        if not self.pins:
            response = route.fetch(url=url, max_redirects=0)
            return int(response.status), dict(response.headers), bytes(response.body())
        ip = self.pins.get(urlsplit(url).hostname or "")
        if ip is None:
            raise BrowserBlocked("destination_not_allowed")
        return pinned_fetch(url, ip, route.request.method, dict(route.request.headers), route.request.post_data_buffer)

    def _approved_send(self, request: Any) -> bool:
        return self._sending and request.method == "POST" and request.is_navigation_request() and request.frame == self._page.main_frame

    def fill(self, selector: str, value: str) -> None:
        """Type into one field of the current page. Filling sends nothing."""
        try:
            self._page.fill(selector, value, timeout=CONTROL_TIMEOUT_MS)
        except Exception:  # noqa: BLE001  (a missing or unusable control is a code, never the text)
            raise BrowserBlocked("control_not_found") from None

    def form(self, selector: str) -> tuple[str, str, str]:
        """Read-only: the action and method of the form that holds one control, and the page's visible text. Sends nothing."""
        try:
            action, method = self._page.eval_on_selector(
                selector,
                "el => { const f = el.form; return [f ? f.action : '', f ? (f.method || 'get') : '']; }",
            )
        except Exception:  # noqa: BLE001  (a missing control is a code, never the text)
            raise BrowserBlocked("control_not_found") from None
        return str(action), str(method), self._page.inner_text("body")[:MAX_TEXT]

    def press(self, selector: str) -> tuple[str, str]:
        """Press one control on the current page. Only the owner's approved action calls this. Its navigation may POST to
        an allowed host; nothing else is allowed to send. Returns the page it ended on and its visible text."""
        self.final = None
        self._sending = True
        try:
            self._page.click(selector, timeout=CONTROL_TIMEOUT_MS)
            with contextlib.suppress(Exception):
                self._page.wait_for_load_state(timeout=CONTROL_TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            raise BrowserBlocked("control_not_found") from None
        finally:
            self._sending = False
        final = self.final or self._page.url
        if not allowed(final, self.hosts, self.schemes):
            raise BrowserBlocked("redirected_off_allow_list")
        return final, self._page.inner_text("body")[:MAX_TEXT]

    def open(self, url: str) -> tuple[str, str]:
        if not allowed(url, self.hosts, self.schemes):
            raise BrowserBlocked("destination_not_allowed")
        self.final = None
        self._opening = True
        try:
            self._page.goto(url)
        except Exception:  # noqa: BLE001  (a navigation that failed or was aborted by the gate: a code, never the text)
            self._fresh_page()  # a refused navigation leaves the page on the browser's error page: start from a clean one
            raise BrowserBlocked("navigation_failed") from None
        finally:
            self._opening = False
        final = self.final or self._page.url
        if not allowed(final, self.hosts, self.schemes):
            raise BrowserBlocked("redirected_off_allow_list")
        return final, self._page.inner_text("body")[:MAX_TEXT]

    def close(self) -> None:
        for step in (self._context.close, self._browser.close, self._pw.stop):
            with contextlib.suppress(Exception):
                step()


class WorkerBrowser:
    """The `Browser` seam over a worker process. Calls are serialised; one that does not answer in time kills the worker and raises."""

    def __init__(
        self,
        hosts: Iterable[str],
        schemes: Iterable[str] = ("https",),
        *,
        no_sandbox: bool = False,
        executable: str | None = None,
        pins: dict[str, str] | None = None,
        session_state: dict[str, Any] | None = None,
    ) -> None:
        env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
        # Playwright finds its installed browsers through the caller's home when no path is set. The worker's home is replaced below,
        # so the caller's default location is resolved first and passed on: otherwise a worker on a machine with browsers under ~/.cache starts, fails to find chromium, and exits without answering.
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache" / "ms-playwright"))
        # A fresh, empty home for this worker only (Chromium needs one). The owner's real home is never passed, and the folder is removed with the worker.
        self._home = tempfile.mkdtemp(prefix="atlas-worker-home-")
        env["HOME"] = self._home
        # Only this package's parent directory: a caller's PYTHONPATH could load other code into the worker.
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
        config = json.dumps(
            {
                "hosts": sorted(hosts),
                "schemes": sorted(schemes),
                "no_sandbox": no_sandbox,
                "executable": executable,
                "pins": pins or {},
                "session_state": session_state,
            }
        )
        try:
            self._proc = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argument list, no shell; the operands are fixed or generated
                [sys.executable, "-s", "-m", "atlas_core.browser_worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                text=True,
                close_fds=True,
            )
        except BaseException:
            shutil.rmtree(self._home, ignore_errors=True)
            raise
        self._lock = threading.Lock()
        self._seq = 0
        try:
            if not (self._proc.stdin is not None):
                raise RuntimeError("invariant violated")
            self._proc.stdin.write(config + "\n")
            self._proc.stdin.flush()
            self._call("ready")
        except BaseException:
            # The caller never receives this object, so nothing else can close it: stop the worker and remove its home here.
            self._proc.kill()
            self._proc.wait()
            shutil.rmtree(self._home, ignore_errors=True)
            raise

    def _call(self, op: str, *args: str) -> Any:
        with self._lock:
            self._seq += 1
            if not (self._proc.stdin is not None and self._proc.stdout is not None):
                raise RuntimeError("invariant violated")
            timer = threading.Timer(CALL_TIMEOUT, self._proc.kill)
            timer.start()
            try:
                self._proc.stdin.write(json.dumps({"id": self._seq, "op": op, "args": list(args)}) + "\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline()
            except (BrokenPipeError, ValueError, OSError):
                line = ""
            finally:
                timer.cancel()
        if not line:
            raise BrowserBlocked("worker_stopped")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise BrowserBlocked(str(reply.get("code", "worker_error")))
        return reply.get("result")

    def fill(self, selector: str, value: str) -> None:
        self._call("fill", selector, value)

    def press(self, selector: str) -> tuple[str, str]:
        final, text = self._call("press", selector)
        return str(final), str(text)

    def form(self, selector: str) -> tuple[str, str, str]:
        action, method, text = self._call("form", selector)
        return str(action), str(method), str(text)

    def open(self, url: str) -> tuple[str, str]:
        final, text = self._call("open", url)
        return str(final), str(text)

    def close(self) -> None:
        with contextlib.suppress(BrowserBlocked):
            self._call("close")
        self._proc.kill()
        self._proc.wait()
        shutil.rmtree(self._home, ignore_errors=True)
