"""UC-061 / UC-062 on the local website: start, progress, results with sources, stop, takeover and exact approval. SYNTHETIC pages, windows,
driver and model; the connector list comes from a real ConnectorHub. One test drives the real Chromium engine against local fixture pages."""

from __future__ import annotations

import contextlib
import re
import sys
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_tasks_web as tasks_web
import atlas_web
from test_site_sessions import CHROMIUM, HAVE_PLAYWRIGHT

from atlas_core.actions import ActionGateway
from atlas_core.browser import FakeBrowser
from atlas_core.browser_engine import WorkerBrowser
from atlas_core.browser_task import BrowserTask
from atlas_core.connectors import ConnectorHub, MemorySecrets

SHOP, OTHER, JOBS = "https://shop.example.invalid", "https://store.example.invalid", "https://jobs.example.invalid"
PAGES = {
    f"{SHOP}/kettle": "Kettle A\nPrice: £35\nWarranty: 2 years",
    f"{OTHER}/kettle": "Kettle B\nPrice: £55\nWarranty: 3 years",
    f"{JOBS}/apply": "Application form",
}
COMPARE = {
    "task": "Compare these kettles, under 40 pounds",
    "pages": f"{SHOP}/kettle\n{OTHER}/kettle",
    "terms": "Price, Warranty",
}
APPLY = {
    "task": "Draft my application",
    "pages": f"{JOBS}/apply",
    "form_url": f"{JOBS}/apply",
    "form_button": "#submit",
    "form_fields": "#name = full_name",
    "facts": "full_name = Sam Example",
}
WINDOWS = [{"app": "TextEdit", "title": "Draft"}]
DESKTOP = {"app": "TextEdit", "window": "Draft", "task": "Write my list and save it", "text": "milk", "button": "Save", "allow": "yes"}


class Link:
    """The Core link's two reads this page makes: the public-research setting and the connector hub's list."""

    def __init__(self, hub=None, internet=True):
        self.hub, self.internet = hub or ConnectorHub(ActionGateway(), MemorySecrets()), internet

    def fetch(self, path):
        if path == tasks_web.RESEARCH_PATH:
            return {"enabled": self.internet, "template": None}
        return self.hub.listing() if path == tasks_web.CONNECTORS_PATH else None


class Driver:
    def __init__(self):
        self.calls = []

    def type(self, app, window, text):
        self.calls.append(("type", text))

    def click(self, app, window, button):
        self.calls.append(("click", button))


class Home:
    def __init__(self, tmp_path, tasks, link=None):
        self.site = atlas_web.Site(tmp_path)
        self.site.tasks, self.site.core_link = tasks, link if link is not None else Link()
        handler = type("TasksHandler", (atlas_web.Handler,), {"site": self.site})
        self.server = atlas_web.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def request(self, path, form=None, cookie=True, host=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if cookie:
            headers["Cookie"] = f"{atlas_web.COOKIE}={self.site.token}"
        if host:
            headers["Host"] = host
        connection.request("GET" if form is None else "POST", path, None if form is None else urlencode(form), headers)
        reply = connection.getresponse()
        return reply.status, reply.read().decode()

    def call(self, path, form=None):
        status, body = self.request(path, form)
        assert status == 200, body
        return body

    def settled(self):
        """The page once the browser task's thread has finished."""
        web = self.site.tasks.web
        if web is not None and web.thread is not None:
            web.thread.join(timeout=60)
        return self.call("/do")

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.site.close()


def fake_tasks(pages=PAGES, browser=None, **extra):
    browser = browser or FakeBrowser(dict(pages))
    tasks = tasks_web.Tasks(browser_on=True, make_browser=lambda hosts, pins: browser, address_of=lambda host: "192.0.2.1", **extra)
    return tasks, browser


@pytest.fixture
def home(tmp_path):
    made = []

    def build(tasks, link=None):
        made.append(Home(tmp_path, tasks, link))
        return made[-1]

    yield build
    for item in made:
        item.close()


def approval_of(page):
    return re.search(r"name='approval' value='([^']+)'", page).group(1)


def test_both_are_off_by_default_and_nothing_is_opened_or_touched(home, monkeypatch):
    monkeypatch.delenv(tasks_web.BROWSER_SWITCH, raising=False)
    monkeypatch.delenv(tasks_web.DESKTOP_SWITCH, raising=False)
    web = home(tasks_web.Tasks.from_environment())
    page = web.call("/do")
    assert tasks_web.BROWSER_SWITCH in page and tasks_web.DESKTOP_SWITCH in page and "<form method='post' action='/do/" not in page
    assert "Browser tasks are off" in web.call("/do/browser/start", COMPARE)
    assert "Desktop tasks are off" in web.call("/do/desktop/start", DESKTOP)
    assert web.site.tasks.web is None and web.site.tasks.desktop is None


def test_the_cores_internet_setting_is_the_second_browser_gate(home):
    tasks, browser = fake_tasks()
    web = home(tasks, Link(internet=False))
    assert "Browser tasks are off" in web.call("/do/browser/start", COMPARE) and browser.opened == []


def test_a_post_needs_the_sign_in_cookie_and_the_local_host(home):
    tasks, browser = fake_tasks()
    web = home(tasks)
    assert web.request("/do/browser/start", COMPARE, cookie=False)[0] == 403
    assert web.request("/do/browser/start", COMPARE, host="evil.example.invalid")[0] == 403
    assert web.request("/do", cookie=False)[0] == 403 and browser.opened == []


def test_the_owner_starts_a_comparison_and_sees_progress_sources_and_cited_results(home):
    tasks, browser = fake_tasks()
    web = home(tasks)
    web.call("/do/browser/start", COMPARE)
    page = web.settled()
    assert "State: <strong>complete</strong>" in page and "Plan from: fixed rules." in page
    assert f"<a href='{SHOP}/kettle'" in page and "<q>Price: £35</q>" in page and "<q>Warranty: 3 years</q>" in page
    assert "Within your limit on Price: yes" in page and "Within your limit on Price: no" in page
    assert f"<li>{OTHER}/kettle: read</li>" in page and browser.sent == []


@pytest.mark.parametrize(("state", "label"), [("not_planned", "fixed rules (the model&#x27;s plan was not accepted)"), ("model_unavailable", "fixed rules")])
def test_without_an_accepted_model_plan_the_fixed_rules_run_and_the_page_says_so(home, state, label):
    class NoPlan(Link):
        def task_plan(self, body):
            return {"state": state, "sources": [], "terms": [], "constraints": [], "form": None, "steps": []}

    tasks, _ = fake_tasks()
    web = home(tasks, NoPlan())
    web.call("/do/browser/start", COMPARE)
    page = web.settled()
    assert f"Plan from: {label}." in page and "State: <strong>complete</strong>" in page


def test_a_connected_app_from_the_connector_hub_is_preferred_unless_the_owner_overrides(home):
    class Ok:
        def check(self, credentials):
            return "ok"

    hub = ConnectorHub(ActionGateway(), MemorySecrets(), {"work": Ok()})
    hub.link("work", {"address": "https://work.example.invalid/x", "token": "synthetic-token"})
    title = next(c["title"] for c in hub.listing()["connectors"] if c["id"] == "work")
    tasks, browser = fake_tasks()
    web = home(tasks, Link(hub))
    form = {**COMPARE, "task": f"Check {title} for kettles"}
    web.call("/do/browser/start", form)
    page = web.settled()
    assert "State: <strong>use_connector</strong>" in page and title in page and browser.opened == []
    web.call("/do/browser/start", {**form, "browser_anyway": "yes"})
    web.settled()
    assert browser.opened


def test_the_draft_is_reviewed_and_sent_once_only_after_the_owners_approval(home):
    tasks, browser = fake_tasks()
    web = home(tasks)
    web.call("/do/browser/start", APPLY)
    page = web.settled()
    assert "Review before sending" in page and "#name: Sam Example" in page and browser.sent == []
    assert "no longer current" in web.call("/do/browser/approve", {"approval": "made-up"}) and browser.sent == []
    approval = approval_of(page)
    web.call("/do/browser/approve", {"approval": approval})
    assert "The approved form was sent once." in web.settled()
    web.call("/do/browser/approve", {"approval": approval})
    web.settled()
    assert [s["fields"] for s in browser.sent] == [{"#name": "Sam Example"}]


class Slow(FakeBrowser):
    """Holds the first page open until the test lets it go."""

    def __init__(self, pages):
        super().__init__(pages)
        self.reached, self.go = threading.Event(), threading.Event()

    def open(self, url):
        self.reached.set()
        assert self.go.wait(timeout=30)
        return super().open(url)


@pytest.mark.parametrize(("verb", "state"), [("stop", "cancelled"), ("takeover", "owner_control")])
def test_progress_is_visible_while_it_works_and_the_owner_can_stop_or_take_over(home, verb, state):
    browser = Slow(dict(PAGES))
    tasks, _ = fake_tasks(browser=browser)
    web = home(tasks)
    web.call("/do/browser/start", COMPARE)
    assert browser.reached.wait(timeout=30)
    page = web.call("/do")
    assert (
        "http-equiv='refresh'" not in page and "<a href='/do'>Refresh</a>" in page and "State: <strong>working</strong>" in page and "/do/browser/stop" in page
    )
    web.call(f"/do/browser/{verb}", {"go": "1"})
    browser.go.set()
    assert f"State: <strong>{state}</strong>" in web.settled() and len(browser.opened) == 1
    if verb == "takeover":
        web.call("/do/browser/handback", {"go": "1"})
        assert "State: <strong>complete</strong>" in web.settled() and browser.opened[-1] == f"{OTHER}/kettle"


def test_a_failed_worker_never_overwrites_a_stop_the_owner_already_made():
    task = BrowserTask(
        "Compare these kettles, under 40 pounds",
        planner=lambda text: "",
        browser=FakeBrowser(dict(PAGES)),
        gateway=None,  # type: ignore[arg-type] - no draft exists, so the gateway is never used
        session=None,  # type: ignore[arg-type]
        allowed_hosts=frozenset({"shop.example.invalid", "store.example.invalid"}),
        enabled=lambda: True,
    )

    def stopped_then_broken() -> None:
        task.cancel()  # the owner's Stop lands while the worker is still running
        raise RuntimeError("page vanished")

    web = tasks_web._Web(task, FakeBrowser(dict(PAGES)), None, [])  # type: ignore[arg-type]
    web.work(stopped_then_broken)
    assert web.thread is not None
    web.thread.join(timeout=10)
    assert task.state == "cancelled" and task.code == "owner_cancelled"


def test_a_worker_that_fails_without_a_stop_is_shown_as_failed():
    task = BrowserTask(
        "Compare these kettles, under 40 pounds",
        planner=lambda text: "",
        browser=FakeBrowser(dict(PAGES)),
        gateway=None,  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        allowed_hosts=frozenset({"shop.example.invalid"}),
        enabled=lambda: True,
    )

    def broken() -> None:
        raise RuntimeError("page vanished")

    web = tasks_web._Web(task, FakeBrowser(dict(PAGES)), None, [])  # type: ignore[arg-type]
    web.work(broken)
    assert web.thread is not None
    web.thread.join(timeout=10)
    assert task.state == "failed" and task.code == "browser_unavailable"


def test_a_host_that_is_not_public_and_plain_http_are_refused(home):
    browser = FakeBrowser({})
    web = home(tasks_web.Tasks(browser_on=True, make_browser=lambda h, p: browser, address_of=lambda host: None))
    assert "is not a public website" in web.call("/do/browser/start", COMPARE)
    assert "full https address" in web.call("/do/browser/start", {**COMPARE, "pages": "http://127.0.0.1/x"})
    assert browser.opened == [] and tasks_web._public_address("127.0.0.1") is None


def desktop_tasks(**extra):
    driver = Driver()
    return tasks_web.Tasks(desktop_on=True, driver=driver, lister=lambda: WINDOWS, **extra), driver


def test_a_desktop_task_is_started_by_the_owner_and_each_step_approved(home):
    tasks, driver = desktop_tasks()
    web = home(tasks)
    assert "Tick the box" in web.call("/do/desktop/start", {k: v for k, v in DESKTOP.items() if k != "allow"}) and tasks.desktop is None
    page = web.call("/do/desktop/start", DESKTOP)
    assert "Approve the next step" in page and "text: milk" in page and "Session: on." in page and driver.calls == []
    page = web.call("/do/desktop/approve", {"approval": approval_of(page)})
    assert "Steps done: 1 of 2" in page and "button: Save" in page
    page = web.call("/do/desktop/approve", {"approval": approval_of(page)})
    assert "State: <strong>completed</strong>" in page and "Session: off." in page
    assert driver.calls == [("type", "milk"), ("click", "Save")] and "desktop.click: done" in page


def test_the_owner_can_take_over_hand_back_and_stop_a_desktop_task(home):
    tasks, driver = desktop_tasks()
    web = home(tasks)
    old = approval_of(web.call("/do/desktop/start", DESKTOP))
    page = web.call("/do/desktop/takeover", {"go": "1"})
    assert "State: <strong>owner_control</strong>" in page and "Session: paused." in page
    assert "no longer current" in web.call("/do/desktop/approve", {"approval": old})
    assert approval_of(web.call("/do/desktop/handback", {"go": "1"})) != old
    page = web.call("/do/desktop/stop", {"go": "1"})
    assert "State: <strong>stopped</strong>" in page and "Session: off." in page and driver.calls == []


def test_a_failed_browser_task_offers_the_desktop_but_never_starts_it(home):
    driver = Driver()
    browser = FakeBrowser({})
    tasks = tasks_web.Tasks(
        browser_on=True, desktop_on=True, make_browser=lambda h, p: browser, address_of=lambda h: "192.0.2.1", driver=driver, lister=lambda: WINDOWS
    )
    web = home(tasks)
    web.call("/do/browser/start", COMPARE)
    page = web.settled()
    assert "State: <strong>unavailable</strong>" in page and "Nothing moves to the desktop by itself." in page
    assert f">{COMPARE['task']}</textarea>" in page.split("New desktop task")[1]
    assert tasks.desktop is None and driver.calls == []


class Fixture:
    """A local site with two product pages and a form that records what is posted to it."""

    def __init__(self):
        self.posts: list[dict[str, list[str]]] = []
        fixture = self
        pages = {
            "/a": "<p>Price: GBP 35</p><p>Warranty: 2 years</p>",
            "/b": "<p>Price: GBP 55</p><p>Warranty: 3 years</p>",
            "/apply": "<p>Application form</p><form method='post' action='/sent'><input id='name' name='name'><button id='submit'>Send</button></form>",
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def _reply(self, status, text):
                body = f"<!doctype html><html><body>{text}</body></html>".encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._reply(200 if self.path in pages else 404, pages.get(self.path, "no"))

            def do_POST(self):
                fixture.posts.append(parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                self._reply(200, "<p>Thank you</p>")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")
def test_the_real_chromium_engine_compares_and_sends_an_approved_draft_on_local_fixture_pages(home):
    with contextlib.closing(Fixture()) as site:
        tasks = tasks_web.Tasks(
            browser_on=True,
            make_browser=lambda hosts, pins: WorkerBrowser(hosts, ["http"], port=site.port, no_sandbox=True, executable=CHROMIUM),
            address_of=lambda host: "127.0.0.1",
            schemes=frozenset({"http"}),
        )
        web = home(tasks)
        web.call("/do/browser/start", {"task": "Compare, under 40", "pages": f"{site.url}/a\n{site.url}/b", "terms": "Price, Warranty"})
        page = web.settled()
        assert "State: <strong>complete</strong>" in page and "<q>Price: GBP 35</q>" in page and "<q>Warranty: 3 years</q>" in page
        web.call(
            "/do/browser/start",
            {
                "task": "Draft my application",
                "pages": f"{site.url}/apply",
                "form_url": f"{site.url}/apply",
                "form_button": "#submit",
                "form_fields": "#name = full_name",
                "facts": "full_name = Sam Example",
            },
        )
        page = web.settled()
        assert "Review before sending" in page and "name: Sam Example" in page and site.posts == []
        web.call("/do/browser/approve", {"approval": approval_of(page)})
        for _ in range(100):
            page = web.settled()
            if "sent once" in page:
                break
            time.sleep(0.1)
        assert "The approved form was sent once." in page and site.posts == [{"name": ["Sam Example"]}]


def test_two_browser_starts_at_once_only_one_task_is_started():
    """F5: busy() check and self.web replacement are one step under the Tasks lock. Two starts that reach the check together:
    one is started, the other gets the 'still working' refusal and no second task. Synthetic pages, no network."""
    from types import SimpleNamespace

    gate = threading.Event()  # keeps the first task alive: its plan call waits here until the test ends
    arrived = threading.Barrier(2)

    class BlockingCore:
        def fetch(self, path):
            return {"enabled": True}

        def task_plan(self, body):
            gate.wait(10)
            return None

    def address_of(host):
        # Both starts reach the public-address check together when nothing holds the lock; with the lock the second one waits.
        with contextlib.suppress(threading.BrokenBarrierError):
            arrived.wait(timeout=0.5)
        return "192.0.2.1"

    browser = FakeBrowser(dict(PAGES))
    tasks = tasks_web.Tasks(browser_on=True, make_browser=lambda hosts, pins: browser, address_of=address_of)
    site = SimpleNamespace(core_link=BlockingCore())
    form = {"task": "compare the kettles", "pages": f"{SHOP}/kettle\n{OTHER}/kettle", "browser_anyway": "yes"}
    results: list[str] = []
    starters = [threading.Thread(target=lambda: results.append(tasks._start_browser(dict(form), site))) for _ in range(2)]
    try:
        for thread in starters:
            thread.start()
        for thread in starters:
            thread.join(timeout=10)
        assert sorted(results) == ["A browser task is still working. Stop it first.", "Started."]
    finally:
        gate.set()
        tasks.close()
