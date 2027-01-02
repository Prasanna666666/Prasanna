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
import functools
import http.client
import json
import os
import shutil
import socket
import ssl
import stat
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
import tempfile
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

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


def _body_matches(body: bytes | None, expected: list[list[str]] | None) -> bool:
    """The POST body is the form the owner approved, field for field (order aside). None means the approval binds the endpoint only."""
    if expected is None:
        return True
    pairs = sorted(parse_qsl((body or b"").decode("utf-8", "replace"), keep_blank_values=True))
    return pairs == sorted((str(k), str(v)) for k, v in expected)


class BrowserBlocked(Exception):
    """A step the engine refused or could not do. Carries a code, never page content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


CONTROL_TIMEOUT_MS = 5000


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
        kept: dict[str, str] = {}
        for name, value in reply.getheaders():
            if name.lower() in ("transfer-encoding", "connection", "content-length", "content-encoding"):
                continue
            if name.lower() == "set-cookie":  # several cookies arrive as several headers: all are kept, newline-joined as Playwright reads them
                kept["set-cookie"] = f"{kept['set-cookie']}\n{value}" if "set-cookie" in kept else value
            else:
                kept[name] = value
        return reply.status, kept, data
    finally:
        connection.close()


def with_cookies(headers: dict[str, str], context: Any, url: str) -> dict[str, str]:
    """The request's headers plus the context's cookies for this address. An intercepted request does not list them, so a request this
    process sends itself (`pinned_fetch`) would otherwise arrive signed out."""
    held = "; ".join(f"{c['name']}={c['value']}" for c in context.cookies([url]))
    return {**{k: v for k, v in headers.items() if k.lower() != "cookie"}, "cookie": held} if held else headers


from .url_policy import allowed  # noqa: E402  (re-exported: the one URL check)


class PlaywrightBrowser:
    """The engine itself. Run inside the worker process, not in the Core."""

    port: int | None = None  # None: https on 443 only (`url_policy.allowed`)
    paths: tuple[str, ...] | None = None  # None: any path on an allowed host

    def __init__(  # noqa: PLR0913  (each is a separate limit or launch choice the caller sets)
        self,
        hosts: Iterable[str],
        schemes: Iterable[str] = ("https",),
        executable: str | None = None,
        no_sandbox: bool = False,
        pins: dict[str, str] | None = None,
        session_state: dict[str, Any] | None = None,
        port: int | None = None,
        *,
        paths: Iterable[str] | None = None,
    ) -> None:
        from playwright.sync_api import sync_playwright

        self.hosts, self.schemes = frozenset(hosts), frozenset(schemes)
        self.port, self.paths = port, None if paths is None else tuple(paths)
        self.blocked = 0
        self.final: str | None = None
        self._sending = False  # true only while an approved press is running
        self._expect: dict[str, Any] | None = None  # the approved press's endpoint and body, set only while that press runs (CON-04)
        self._opening = False  # true only while the owner's own open() navigation runs
        self._page: Any = None
        self._pw = sync_playwright().start()
        args = ["--no-sandbox"] if no_sandbox else []
        self.pins = dict(pins or {})  # host -> the public address the Core checked: connections go to that address and nowhere else
        self._browser = self._pw.chromium.launch(headless=True, executable_path=executable, args=args)
        state_arg: Any = session_state  # a storage_state dict from the owner's encrypted pass, or None
        self._signed_in = session_state is not None
        self._context = self._browser.new_context(
            accept_downloads=False, service_workers="block", permissions=[], java_script_enabled=True, storage_state=state_arg
        )
        self._context.route("**/*", self._gate)
        self._context.route_web_socket("**/*", self._refuse_web_socket)
        self._fresh_page()

    def _refuse_web_socket(self, socket: Any) -> None:
        """The request gate never sees a WebSocket, so none is opened."""
        self.blocked += 1
        socket.close()

    def state(self) -> dict[str, Any]:
        """The context's cookies and local storage as they are now, for the owner's pass."""
        return dict(self._context.storage_state())

    def _fresh_page(self) -> None:
        with contextlib.suppress(Exception):
            if getattr(self, "_page", None) is not None:
                self._page.close()
        self._page = self._context.new_page()
        self._page.set_default_timeout(PAGE_TIMEOUT_MS)

    def _gate(self, route: Any) -> None:
        """Every request is judged here, and every redirect hop is followed HERE (never by the browser, which would follow it unseen): each hop must be on the allow-list before anything is requested from it."""
        request = route.request
        if request.method not in ("GET", "HEAD"):
            if not self._approved_send(request):
                # a page can read and nothing more: no form post, no script request that changes anything, even on an allowed host.
                # The one exception is the page navigation that an APPROVED press starts, bound to its endpoint and body (CON-04).
                self.blocked += 1
                route.abort()
                return
            self._expect = None  # one approval, one effect: a second send from the same press is refused
        navigation = request.is_navigation_request() and request.frame == self._page.main_frame
        url, method, body = request.url, request.method, request.post_data_buffer
        try:
            for _hop in range(MAX_REDIRECTS + 1):
                if not self._allowed(url):
                    raise BrowserBlocked("destination_not_allowed")
                if self._carries_data(url, navigation):
                    # R8-P1-3 / UC-L28: a query string that carries data is an outbound send, not a read. Every hop is checked, including
                    # one reached by a redirect, so a query-less page request cannot be bounced into a query send.
                    raise BrowserBlocked("query_carries_data")
                status, headers, data = self._fetch(route, url, method, body)
                location = next((v for k, v in headers.items() if k.lower() == "location"), None)
                if status in REDIRECTS and location:
                    if method not in ("GET", "HEAD"):
                        if status in (307, 308):
                            raise BrowserBlocked("redirect_resends_send")  # the browser would send the approved body to the new place
                        method, body = "GET", None  # 301-303 after a POST: the new place is read with no body, as the browser does
                    url = urljoin(url, location)
                    continue
                if navigation:
                    self.final = url  # where the page really ended up, after the hops that were allowed
                route.fulfill(status=status, headers=headers, body=data)
                return
            raise BrowserBlocked("too_many_redirects")
        except Exception:  # noqa: BLE001  (a refusal or a failure: the request is dropped, nothing is returned)
            self.blocked += 1
            route.abort()

    def _allowed(self, url: str) -> bool:
        return allowed(url, self.hosts, self.schemes, self.port, self.paths)

    def _carries_data(self, url: str, navigation: bool) -> bool:
        """A GET or HEAD with a query string may carry data out, so only the owner's own main-frame navigation may carry one:
        the open the owner asked for, or the press the owner approved (nothing the page's scripts start during it). Every other query-bearing
        request is refused, including same-host static resources (R10 finding, UC-L28). Query-less requests are not affected."""
        if not urlsplit(url).query:
            return False
        if navigation:
            return not (self._sending or self._opening)
        return True  # any other query-bearing GET, even a same-host image or script, could carry page data out (R10 finding)

    def _fetch(self, route: Any, url: str, method: str, body: bytes | None) -> tuple[int, dict[str, str], bytes]:
        """With pins, this process connects to the checked address itself (nothing resolves the name again); without, Playwright makes the request.
        `method` and `body` are the request's own, or, for a redirect hop, what the browser would send there."""
        if not self.pins:
            response = route.fetch(url=url, max_redirects=0, method=method, post_data=body)
            return int(response.status), dict(response.headers), bytes(response.body())
        ip = self.pins.get(urlsplit(url).hostname or "")
        if ip is None:
            raise BrowserBlocked("destination_not_allowed")
        headers = dict(route.request.headers)
        if self._signed_in:
            headers = with_cookies(headers, self._context, url)
        return pinned_fetch(url, ip, method, headers, body)

    def _approved_send(self, request: Any) -> bool:
        """The one POST an approved press may make: the owner's main-frame navigation, to the endpoint the owner approved, with exactly the
        form values the owner approved (CON-04). A changed endpoint, value or added field is refused, and so is any send without an approval."""
        expect = self._expect
        return (
            expect is not None
            and self._sending
            and request.method == "POST"
            and request.is_navigation_request()
            and request.frame == self._page.main_frame
            and request.url == expect["action"]
            and _body_matches(request.post_data_buffer, expect.get("body"))
        )

    def fill(self, selector: str, value: str) -> None:
        """Type into one field of the current page. Filling sends nothing."""
        try:
            self._page.fill(selector, value, timeout=CONTROL_TIMEOUT_MS)
        except Exception:  # noqa: BLE001  (a missing or unusable control is a code, never the text)
            raise BrowserBlocked("control_not_found") from None

    def form(self, selector: str) -> tuple[str, str, str, list[list[str]]]:
        """Read-only: the action and method of the form that holds one control, the page's visible text, and the form's values as
        the browser would send them (name and value pairs, including the control itself when it submits). Sends nothing."""
        try:
            action, method, entries = self._page.eval_on_selector(
                selector,
                """el => {
                    const f = el.form;
                    if (!f) return ['', 'get', []];
                    const pairs = [];
                    for (const [k, v] of new FormData(f)) if (typeof v === 'string') pairs.push([k, v]);
                    if (el.name && (el.type === 'submit' || el.type === 'image')) pairs.push([el.name, el.value]);
                    return [f.action, f.method || 'get', pairs];
                }""",
            )
        except Exception:  # noqa: BLE001  (a missing control is a code, never the text)
            raise BrowserBlocked("control_not_found") from None
        pairs = [[str(k), str(v)] for k, v in entries]
        return str(action), str(method), self._page.inner_text("body")[:MAX_TEXT], pairs

    def press(self, selector: str, expect: dict[str, Any] | None = None) -> tuple[str, str]:
        """Press one control on the current page. Only the owner's approved action calls this. Its navigation may POST to
        an allowed host, and only as `expect` says: the endpoint and, unless it is None, the exact form values (CON-04). Nothing else is
        allowed to send. Returns the page it ended on and its visible text."""
        self.final = None
        self._sending = True
        self._expect = expect
        try:
            self._page.click(selector, timeout=CONTROL_TIMEOUT_MS)
            with contextlib.suppress(Exception):
                self._page.wait_for_load_state(timeout=CONTROL_TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            raise BrowserBlocked("control_not_found") from None
        finally:
            self._sending = False
            self._expect = None
        final = self.final or self._page.url
        if not self._allowed(final):
            raise BrowserBlocked("redirected_off_allow_list")
        return final, self._page.inner_text("body")[:MAX_TEXT]

    def open(self, url: str) -> tuple[str, str]:
        """Open a URL in the browser if it is allowed, and return the final URL and page text."""
        if not self._allowed(url):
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
        if not self._allowed(final):
            raise BrowserBlocked("redirected_off_allow_list")
        return final, self._page.inner_text("body")[:MAX_TEXT]

    def close(self) -> None:
        """Close the browser context, browser and playwright session, in that order."""
        for step in (self._context.close, self._browser.close, self._pw.stop):
            with contextlib.suppress(Exception):
                step()


WORKER_HOME_PREFIX = "atlas-worker-home-"  # the name every worker home is created with (tempfile prefix)
_PROCESS_STARTED = time.time()  # a worker home older than this process was left by an earlier run


@functools.lru_cache(maxsize=1)
def _sweep_once() -> None:
    """The sweep runs once per process, at the first worker start."""
    _sweep_stale_worker_homes()


def _sweep_stale_worker_homes(folder: str | Path | None = None) -> int:
    """R3: remove worker homes an earlier process left behind after it stopped without closing its browser. Only folders named with the worker
    prefix, owned by this user, not links, and last changed before this process started are removed. Returns how many were removed."""
    root = Path(folder) if folder is not None else Path(tempfile.gettempdir())
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        if not entry.name.startswith(WORKER_HOME_PREFIX):
            continue
        try:
            info = entry.lstat()
        except OSError:
            continue
        owned = not hasattr(os, "getuid") or info.st_uid == os.getuid()
        if not stat.S_ISDIR(info.st_mode) or not owned or info.st_mtime >= _PROCESS_STARTED:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


class WorkerBrowser:
    """The `Browser` seam over a worker process. Calls are serialised; one that does not answer in time kills the worker and raises."""

    def __init__(  # noqa: PLR0913  (each is a separate limit or launch choice the caller sets)
        self,
        hosts: Iterable[str],
        schemes: Iterable[str] = ("https",),
        *,
        no_sandbox: bool = False,
        executable: str | None = None,
        pins: dict[str, str] | None = None,
        session_state: dict[str, Any] | None = None,
        port: int | None = None,
        paths: Iterable[str] | None = None,
    ) -> None:
        _sweep_once()  # R3: once per process, before this worker's own home is made
        env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
        # Playwright finds its installed browsers through the caller's home when no path is set. The worker's home is replaced below,
        # so the caller's default location is resolved first and passed on: otherwise a worker on a machine with browsers under ~/.cache starts, fails to find chromium, and exits without answering.
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache" / "ms-playwright"))
        # A fresh, empty home for this worker only (Chromium needs one). The owner's real home is never passed, and the folder is removed with the worker.
        self._home = tempfile.mkdtemp(prefix=WORKER_HOME_PREFIX)
        env["HOME"] = self._home
        env["TMPDIR"] = self._home  # the only folder the confined worker may write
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
                "port": port,
                "paths": None if paths is None else list(paths),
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
            confined = self._call("ready")
            expected = "landlock" if sys.platform.startswith("linux") else "process_only"
            if confined != expected:  # the worker must report the file confinement it applied to itself; anything else is not used
                raise BrowserBlocked("unconfined_worker")
        except BaseException:
            # The caller never receives this object, so nothing else can close it: stop the worker and remove its home here.
            self._proc.kill()
            self._proc.wait()
            shutil.rmtree(self._home, ignore_errors=True)
            raise

    def _call(self, op: str, *args: Any) -> Any:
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
        """Fill a form field in the browser engine."""
        self._call("fill", selector, value)

    def press(self, selector: str, expect: dict[str, Any] | None = None) -> tuple[str, str]:
        """Press a control in the browser engine and return the final URL and text."""
        final, text = self._call("press", selector, expect)
        return str(final), str(text)

    def form(self, selector: str) -> tuple[str, str, str, list[list[str]]]:
        """Return the form details of the current page as a URL, method, text and field entries."""
        action, method, text, entries = self._call("form", selector)
        return str(action), str(method), str(text), [[str(k), str(v)] for k, v in entries]

    def open(self, url: str) -> tuple[str, str]:
        """Open a URL through the isolated engine and return the final URL and text."""
        final, text = self._call("open", url)
        return str(final), str(text)

    def state(self) -> dict[str, Any]:
        """Return the current state of the isolated browser engine."""
        return dict(self._call("state"))

    def close(self) -> None:
        """Close the isolated browser engine, ignoring failures on shutdown."""
        try:
            with contextlib.suppress(BrowserBlocked, ValueError):  # ValueError: a garbled reply (bad JSON) from a worker that is going away
                self._call("close")
        finally:  # R3: the worker is stopped and its home removed whatever the reply was
            self._proc.kill()
            self._proc.wait()
            shutil.rmtree(self._home, ignore_errors=True)
