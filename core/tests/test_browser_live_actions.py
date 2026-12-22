"""Owner-approved fill, press and sign-in on a REAL Chromium page (Playwright, in the browser worker). Synthetic local pages on
127.0.0.1 only; the server records every request so the tests can see exactly what was sent. Skipped where Chromium is missing."""

from __future__ import annotations

import http.server
import os
import threading
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.browser import BrowserSession, register_browser_actions
from atlas_core.browser import run_browser_workflow as run
from atlas_core.browser_engine import WorkerBrowser

CHROMIUM = os.environ.get("ATLAS_TEST_CHROMIUM") or next((str(p) for p in (Path("/opt/pw-browsers/chromium"),) if p.exists()), None)
try:
    import playwright  # noqa: F401

    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False
pytestmark = pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")

PAGES = {
    "/form": "<html><body><h1>Order</h1><form method='post' action='/order'>"
    "<input id='email' name='email'><button id='order' type='submit'>Place order</button></form></body></html>",
    "/login": "<html><body><h1>Sign in</h1><form method='post' action='/login'>"
    "<input id='username' name='username'><input id='password' name='password' type='password'>"
    "<button id='submit' type='submit'>Log in</button></form></body></html>",
    "/auto": "<html><body><form id='f' method='post' action='/order'><input name='email' value='sneaky@example.invalid'></form>"
    "<script>document.getElementById('f').submit()</script></body></html>",
}


class Server:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, str]]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                body = PAGES.get(self.path, "<html><body>Not here</body></html>").encode()
                self._reply(200, body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                fields = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
                outer.posts.append((self.path, fields))
                self._reply(200, b"<html><body>Thank you for your order</body></html>" if self.path == "/order" else b"<html><body>Welcome back</body></html>")

            def _reply(self, status, body):
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def world():
    server = Server()
    browser = WorkerBrowser(["127.0.0.1"], ["http"], no_sandbox=True, executable=CHROMIUM)
    creds = {"shop": ("owner@example.invalid", "correct-horse-battery")}
    login = {"username": "#username", "password": "#password", "submit": "#submit"}  # this page's own selectors
    session = BrowserSession(browser, creds.get, login_fields=login)
    gateway = ActionGateway()
    register_browser_actions(gateway, session)
    yield server, browser, session, gateway
    browser.close()
    server.close()


def allowed(server):
    return frozenset({"127.0.0.1"})


def test_a_press_is_not_sent_without_approval_and_is_sent_once_with_it(world):
    server, browser, session, gateway = world
    steps = [("open", f"{server.base}/form"), ("fill", "#email", "owner@example.invalid"), ("press", "#order")]
    first = run(browser, steps, allowed_hosts=allowed(server), gateway=gateway, session=session, is_public=lambda h: True, schemes=frozenset({"http"}))
    assert first.status == "needs_approval" and server.posts == []
    approval = first.outcomes[-1].approval_id
    payload = dict(first.outcomes[-1].exact_payload)
    form = payload.pop("form")  # the approved form's action, method and a digest of its terms (R8-P1-2)
    assert payload == {"host": "127.0.0.1", "selector": "#order", "fields": {"#email": "owner@example.invalid"}}
    assert form["method"] == "POST" and len(form["terms"]) == 64
    assert gateway.grant(approval, by_owner=True)
    done = run(
        browser,
        steps,
        allowed_hosts=allowed(server),
        gateway=gateway,
        session=session,
        approvals={2: approval},
        is_public=lambda h: True,
        schemes=frozenset({"http"}),
    )
    assert done.status == "completed", done
    assert server.posts == [("/order", {"email": "owner@example.invalid"})]
    replay = run(
        browser,
        steps,
        allowed_hosts=allowed(server),
        gateway=gateway,
        session=session,
        approvals={2: approval},
        is_public=lambda h: True,
        schemes=frozenset({"http"}),
    )
    assert replay.status == "completed" and len(server.posts) == 1  # the same action is replayed from its record, never sent twice


def test_a_value_changed_after_approval_is_never_sent(world):
    server, browser, session, gateway = world
    steps = [("open", f"{server.base}/form"), ("fill", "#email", "owner@example.invalid"), ("press", "#order")]
    approval = (
        run(browser, steps, allowed_hosts=allowed(server), gateway=gateway, session=session, is_public=lambda h: True, schemes=frozenset({"http"}))
        .outcomes[-1]
        .approval_id
    )
    gateway.grant(approval, by_owner=True)
    changed = [("open", f"{server.base}/form"), ("fill", "#email", "someone.else@example.invalid"), ("press", "#order")]
    result = run(
        browser,
        changed,
        allowed_hosts=allowed(server),
        gateway=gateway,
        session=session,
        approvals={2: approval},
        is_public=lambda h: True,
        schemes=frozenset({"http"}),
    )
    assert result.status != "completed" and server.posts == []


def test_sign_in_sends_the_owners_password_only_after_approval_and_never_records_it(world):
    server, browser, session, gateway = world
    steps = [("open", f"{server.base}/login"), ("sign_in", "shop")]
    pending = run(browser, steps, allowed_hosts=allowed(server), gateway=gateway, session=session, is_public=lambda h: True, schemes=frozenset({"http"}))
    assert pending.status == "needs_approval" and server.posts == []
    assert "correct-horse-battery" not in repr(pending.outcomes[-1].exact_payload)
    approval = pending.outcomes[-1].approval_id
    gateway.grant(approval, by_owner=True)
    done = run(
        browser,
        steps,
        allowed_hosts=allowed(server),
        gateway=gateway,
        session=session,
        approvals={1: approval},
        is_public=lambda h: True,
        schemes=frozenset({"http"}),
    )
    assert done.status == "completed", done
    assert server.posts == [("/login", {"username": "owner@example.invalid", "password": "correct-horse-battery"})]
    assert "correct-horse-battery" not in repr(gateway.receipts()) and "correct-horse-battery" not in repr(done)


def test_a_missing_control_is_refused_and_nothing_is_sent(world):
    # The form behind a missing control cannot be read, so the press is refused before any approval is asked for (R8-P1-2).
    server, browser, session, gateway = world
    steps = [("open", f"{server.base}/form"), ("fill", "#email", "x"), ("press", "#no-such-button")]
    result = run(browser, steps, allowed_hosts=allowed(server), gateway=gateway, session=session, is_public=lambda h: True, schemes=frozenset({"http"}))
    assert result.status == "failed" and result.code == "control_not_found" and server.posts == []


def test_a_page_that_sends_by_itself_is_still_not_allowed_to_send(world):
    server, browser, _session, _gateway = world
    browser.open(f"{server.base}/auto")
    assert server.posts == []  # only an approved press may send; a page's own script cannot


def test_a_site_login_is_stored_in_the_secret_store_and_used_only_by_the_approved_sign_in(world):
    from atlas_core.browser import site_login_source, store_site_login
    from atlas_core.connectors import MemorySecrets

    server, browser, _session, _gateway = world
    secrets = MemorySecrets()
    store_site_login(secrets, "shop", "owner@example.invalid", "correct-horse-battery")
    lookup = site_login_source(secrets)
    assert lookup("shop") == ("owner@example.invalid", "correct-horse-battery")
    assert lookup("unknown") is None and lookup("../etc") is None
    session = BrowserSession(browser, lookup, login_fields={"username": "#username", "password": "#password", "submit": "#submit"})
    gateway2 = ActionGateway()
    register_browser_actions(gateway2, session)
    steps = [("open", f"{server.base}/login"), ("sign_in", "shop")]
    pending = run(
        browser, steps, allowed_hosts=frozenset({"127.0.0.1"}), gateway=gateway2, session=session, is_public=lambda h: True, schemes=frozenset({"http"})
    )
    assert server.posts == []
    gateway2.grant(pending.outcomes[-1].approval_id, by_owner=True)
    done = run(
        browser,
        steps,
        allowed_hosts=frozenset({"127.0.0.1"}),
        gateway=gateway2,
        session=session,
        approvals={1: pending.outcomes[-1].approval_id},
        is_public=lambda h: True,
        schemes=frozenset({"http"}),
    )
    assert done.status == "completed"
    assert server.posts == [("/login", {"username": "owner@example.invalid", "password": "correct-horse-battery"})]
    with pytest.raises(ValueError):
        store_site_login(secrets, "Bad Name", "u", "p")


def test_an_approved_web_buy_is_run_by_the_real_browser_executor_and_sent_once(world):
    from atlas_core import web_task as wt

    server, browser, _session, _gateway = world
    gateway = ActionGateway()
    wt.register(gateway, wt.browser_executor(browser, frozenset({"127.0.0.1"}), frozenset({"http"})))
    _, acts = wt.split(
        [{"kind": "act", "action": "buy", "payload": {"url": f"{server.base}/form", "selector": "#order", "fields": {"#email": "owner@example.invalid"}}}],
        is_public=lambda u: True,
    )
    result = wt.approve(gateway, wt.prepare(gateway, acts, "live-1"))
    assert result == {"done": ["buy"], "stopped_at": None, "code": "all_done"}
    assert server.posts == [("/order", {"email": "owner@example.invalid"})]  # the approved field reached the page, once
