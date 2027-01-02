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
    assert "Undone" in apple_web.undo(link.undo, {"action_id": action_id}) and apple.reminders == {}
    assert client.routes == [("/v1/actions", "apple_reminders.create"), ("/v1/actions/undo", None)]


def test_a_note_is_added_and_a_blank_title_is_refused_with_nothing_changed(core_link):
    link, _, apple = core_link
    assert "Note added." in apple_web.add(link.apple_action, "note", {"title": "Trip ideas", "body": "Lisbon in May."})
    assert [note["title"] for note in apple.notes.values()] == ["Trip ideas"]
    refused = apple_web.add(link.apple_action, "reminder", {"title": "   "})
    assert "Please give a title" in refused and apple.reminders == {}


def test_the_link_sends_only_the_four_apple_actions_and_well_formed_undo_ids():
    sent = []

    class Spy:
        def post_json(self, target, body):
            sent.append(target)
            return {"status": "done"}

    link = atlas_core_link.CoreLink(Spy())
    for name in ("calendar.send_invitation", "notes.create", "reminders.create", "apple_reminders.delete"):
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


REMINDER_ID = "x-apple-reminder://5C1E7B2A-0001"
NOTE_ID = "x-coredata://ABCD/ICNote/p42"


def synced(docs, apple):
    """A sync of one open reminder, one done reminder, one reminder from an older sync (no id) and one note, into the documents folder."""
    from test_apple_sources import FakeNotes, FakeReminders

    from atlas_core import apple_sources

    apple.reminders[REMINDER_ID] = {"list": "Home", "title": "Renew passport", "notes": "", "done": False}
    apple.notes[NOTE_ID] = {"folder": "Travel", "title": "Trip ideas", "body": "Lisbon in May."}
    reminders = [
        apple_sources.Reminder("Renew passport", None, "", False, "Home", REMINDER_ID),
        apple_sources.Reminder("Paid already", None, "", True, "Home", "x-apple-reminder://5C1E7B2A-0002"),
        apple_sources.Reminder("Older sync", None, "", False, "Home"),
    ]
    notes = [apple_sources.Note("Trip ideas", "Lisbon in May.", "Travel", NOTE_ID)]
    apple_sources.export(docs, FakeReminders(reminders), FakeNotes(notes))


def test_the_page_lists_open_synced_reminders_and_notes_with_their_apple_ids(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    synced(docs, FakeApple())
    assert apple_web.open_reminders(docs) == [{"id": REMINDER_ID, "title": "Renew passport", "list": "Home"}]
    assert apple_web.synced_notes(docs) == [{"id": NOTE_ID, "title": "Travel / Trip ideas"}]
    page = apple_web.apple_page(True, docs=docs).decode()
    assert "Renew passport" in page and "Paid already" not in page and "Older sync" not in page and "/apple/done" in page and "/apple/append" in page
    assert apple_web.open_reminders(tmp_path / "missing") == [] and apple_web.synced_notes(None) == []


def test_marking_a_synced_reminder_done_and_adding_to_a_note_go_through_the_gateway_and_undo(tmp_path, core_link):
    link, client, apple = core_link
    apple.reminders[REMINDER_ID] = {"list": "Home", "title": "Renew passport", "notes": "", "done": False}
    apple.notes[NOTE_ID] = {"folder": "Travel", "title": "Trip ideas", "body": "Lisbon in May."}
    done = apple_web.change(link.apple_action, "done", {"id": REMINDER_ID})
    assert "Reminder marked done." in done and apple.reminders[REMINDER_ID]["done"] is True
    action_id = done.split("name='action_id' value='")[1][:16]
    assert "Undone" in apple_web.undo(link.undo, {"action_id": action_id}) and apple.reminders[REMINDER_ID]["done"] is False
    added = apple_web.change(link.apple_action, "append", {"id": NOTE_ID, "text": "Check the tram pass."})
    assert "Text added to the note." in added and apple.notes[NOTE_ID]["body"] == "Lisbon in May.\nCheck the tram pass."
    assert ("/v1/actions", "apple_reminders.complete") in client.routes and ("/v1/actions", "apple_notes.append") in client.routes


def test_an_item_id_not_from_a_sync_or_empty_text_is_refused_before_anything_is_sent():
    sent = []
    run = lambda name, payload: sent.append(name)  # noqa: E731
    assert "not in the last sync" in apple_web.change(run, "done", {"id": "calendar.send_invitation"})
    assert "not in the last sync" in apple_web.change(run, "append", {"id": "x-coredata://a b", "text": "x"})
    assert "Please type the text" in apple_web.change(run, "append", {"id": NOTE_ID, "text": "  "})
    assert sent == []
