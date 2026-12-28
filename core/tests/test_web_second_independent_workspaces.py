"""Normal owner HTTP routes for the second independent local workspace batch."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from urllib.parse import urlencode

import atlas_projects_web as projects
import atlas_web
import pytest
from test_operations_api import OpsWorld
from test_projects_web import Link as ProjectsLink
from test_projects_web import form
from test_task_activity_web import TASK, Reader, receipt, record
from test_voice_web import FakeOnDevice

from atlas_core.speech import SpeechInput


class LocalSite:
    def __init__(self, path):
        self.site = atlas_web.Site(path)
        handler = type("WorkspaceHandler", (atlas_web.Handler,), {"site": self.site})
        self.server = atlas_web.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        reply, _, headers = self.call("GET", "/?token=" + self.site.token, signed=False)
        assert reply == 303
        self.cookie = headers["Set-Cookie"].split(";", 1)[0]

    def call(self, method, path, form=None, *, signed=True, kind="application/x-www-form-urlencoded", accept=""):
        headers = {"Content-Type": kind}
        if accept:
            headers["Accept"] = accept
        if signed:
            headers["Cookie"] = self.cookie
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        try:
            body = urlencode(form) if isinstance(form, dict) else form
            connection.request(method, path, body, headers)
            reply = connection.getresponse()
            return reply.status, reply.read(), dict(reply.getheaders())
        finally:
            connection.close()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.site.close()


@pytest.fixture
def local(tmp_path):
    made = LocalSite(tmp_path)
    yield made
    made.close()


class ActivityLink(Reader):
    def receipts_page(self, cursor="", receipt=""):
        return None

    def fetch(self, path):
        return None


def test_actual_activity_page_stops_only_selected_task(local):
    link = ActivityLink()
    local.site.core_link = link
    status, body, _ = local.call("GET", "/actions")
    assert status == 200 and b"Task progress" in body and b"Compare documents" in body
    status, _, headers = local.call("POST", "/actions/task/stop", {"task": TASK})
    assert status == 303 and "notice=" in headers["Location"]
    status, body, _ = local.call("GET", headers["Location"])
    assert status == 200 and b"Stop requested" in body
    assert link.value["cancel_requested"] is True


def test_actual_activity_page_shows_exact_receipt_and_refuses_stop_after_finish(local):
    link = ActivityLink()
    link.value = record("completed")
    link.final = receipt("completed")
    local.site.core_link = link
    status, body, _ = local.call("GET", "/actions?task=" + TASK)
    assert status == 200 and b"Final receipt" in body and b"audit0001" in body
    assert b"Stop task" not in body and b"Completed" in body
    status, _, headers = local.call("POST", "/actions/task/stop", {"task": TASK})
    assert status == 303
    status, body, _ = local.call("GET", headers["Location"])
    assert status == 200 and b"already ended" in body
    assert not any(call[0] == "POST" and str(call[1]).endswith("/cancel") for call in link.calls)


def test_actual_projects_page_creates_local_reviewed_record(tmp_path, local):
    (tmp_path / "core-data").mkdir()
    world = OpsWorld(tmp_path / "core-data")
    try:
        core = world.build()
        link = ProjectsLink(world, core)
        local.site.core_link = link
        status, body, _ = local.call("GET", projects.ROUTE)
        assert status == 200
        status, body, _ = local.call("POST", projects.CREATE, form(1, title="Synthetic project"))
        assert status == 200 and b"Saved to your local records" in body
        assert b"Synthetic project" in local.call("GET", projects.ROUTE)[1]
        assert world.sent == [] and world.erased == []
    finally:
        world.close()


def test_actual_voice_json_review_adds_no_chat_and_never_redirects_transcript(local):
    local.site.speech = SpeechInput(FakeOnDevice([{"text": "synthetic request", "confidence": 0.95}]))
    status, body, _ = local.call("GET", "/voice")
    assert status == 200 and b"Read the recording" in body
    # The recognizer test fixture handles a synthetic WAV locally, no real microphone.
    status, body, _ = local.call("POST", "/voice/listen", b"RIFF synthetic", kind="audio/wav")
    data = json.loads(body)
    assert status == 200 and data["status"] == "needs_review"
    status, body, headers = local.call(
        "POST", "/voice/review", {"draft_id": data["draft_id"], "text": "Reviewed local text", "edited": "1"}, accept="application/json"
    )
    assert status == 200 and "Location" not in headers and json.loads(body)["text"] == "Reviewed local text"
