"""APL-01: the website's Reminders and Notes page adds a reminder or a note through the Core's Action Gateway and can undo it.
Only the two create actions can be sent through the website's link. Synthetic only: a fake Apple driver behind a real Core, and a real
local server with the same sign-in as the security tests."""

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

import pytest
from test_apple_actions import FakeApple
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

import atlas_apple_web as apple_web
import atlas_core_link
from atlas_web import COOKIE, Handler, Site


class CoreClient:
    """The website's signed client, replaced by direct signed calls to a real Core's API; records every route it is asked for."""

    def __init__(self, world, core):
        self.call, self.routes = _api(world, core), []

    def post_json(self, target, body):
        self.routes.append((target, body.get("action")))
        return self.call("POST", target, body)


@pytest.fixture
def core_link(tmp_path):
    apple = FakeApple()
    world = OpsWorld(tmp_path, apple_driver=apple)
    core = world.build()
    client = CoreClient(world, core)
    yield atlas_core_link.CoreLink(client), client, apple
    world.close()


def test_a_reminder_is_added_through_the_gateway_and_undone(core_link):
    link, client, apple = core_link
    notice = apple_web.add(link.apple_action, "reminder", {"title": "Renew passport", "list": "Home"})
    assert "Reminder added." in notice and "/apple/undo" in notice
    (item,) = apple.reminders
    assert apple.reminders[item] == {"list": "Home", "title": "Renew passport", "notes": "", "done": False}
    action_id = notice.split("name='action_id' value='")[1][:16]
    assert "removed again" in apple_web.undo(link.undo, {"action_id": action_id}) and apple.reminders == {}
    assert client.routes == [("/v1/actions", "apple_reminders.create"), ("/v1/actions/undo", None)]


def test_a_note_is_added_and_a_blank_title_is_refused_with_nothing_changed(core_link):
    link, _, apple = core_link
    assert "Note added." in apple_web.add(link.apple_action, "note", {"title": "Trip ideas", "body": "Lisbon in May."})
    assert [note["title"] for note in apple.notes.values()] == ["Trip ideas"]
    refused = apple_web.add(link.apple_action, "reminder", {"title": "   "})
    assert "Please give a title" in refused and apple.reminders == {}


def test_the_link_sends_only_the_two_apple_creates_and_well_formed_undo_ids():
    sent = []

    class Spy:
        def post_json(self, target, body):
            sent.append(target)
            return {"status": "done"}

    link = atlas_core_link.CoreLink(Spy())
    for name in ("calendar.send_invitation", "notes.create", "apple_reminders.complete", "apple_notes.append"):
        assert link.apple_action(name, {"title": "x"}) is None
    assert link.undo("not-an-id") is None and link.undo("0123456789abcdef") == {"status": "done"}
    assert sent == ["/v1/actions/undo"]


def test_without_the_core_the_page_offers_nothing_and_text_is_escaped():
    assert "not connected" in apple_web.apple_page(False).decode() and "/apple/reminder" not in apple_web.apple_page(False).decode()
    assert "did not answer" in apple_web.add(None, "reminder", {"title": "x"})
    page = apple_web.apple_page(True, apple_web.add(lambda name, payload: {"status": "failed", "code": "<b>"}, "note", {"title": "x"})).decode()
    assert "<b>" not in page and "could not be done" in page


def test_the_website_routes_need_the_sign_in_and_add_through_the_link(tmp_path, core_link):
    link, _, apple = core_link
    site = Site(tmp_path / "docs", save_topics=False)
    site.core_link = link
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]

        def post(path, form, cookie):
            conn = HTTPConnection("127.0.0.1", port, timeout=10)
            body = urlencode(form).encode()
            conn.request(
                "POST", path, body=body, headers={"Host": "127.0.0.1", "Cookie": f"{COOKIE}={cookie}", "Content-Type": "application/x-www-form-urlencoded"}
            )
            reply = conn.getresponse()
            return reply.status, reply.read().decode()

        assert post("/apple/reminder", {"title": "Pay boiler"}, "wrong")[0] == 403 and apple.reminders == {}
        status, page = post("/apple/reminder", {"title": "Pay boiler"}, site.token)
        assert status == 200 and "Reminder added." in page
        assert [item["title"] for item in apple.reminders.values()] == ["Pay boiler"]
    finally:
        httpd.shutdown()
        httpd.server_close()
