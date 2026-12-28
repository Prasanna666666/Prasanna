"""Owner-facing local routes for independently developed Atlas workspaces.

Synthetic records/granted report responses only. No live services or personal data.
"""

from __future__ import annotations

import re
import threading
from html import unescape
from http.client import HTTPConnection
from urllib.parse import urlencode

import atlas_emergency_web as emergency
import atlas_home_web as home
import atlas_rehearsal_web as practice
import atlas_web
import pytest
from test_decision_workspace import moving
from test_emergency_web import NOTE, Page
from test_energy_analysis import report
from test_news_web import NEWS_TEXT, Link

from atlas_core.emergency_packet import read_packet


class LocalSite:
    def __init__(self, path):
        self.site = atlas_web.Site(path)
        handler = type("WorkspaceHandler", (atlas_web.Handler,), {"site": self.site})
        self.server = atlas_web.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        reply, _, headers = self.call("GET", "/?token=" + self.site.token, signed=False)
        assert reply == 303
        self.cookie = headers["Set-Cookie"].split(";", 1)[0]

    def call(self, method, path, form=None, *, signed=True):
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if signed:
            headers["Cookie"] = self.cookie
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        try:
            connection.request(method, path, None if form is None else urlencode(form), headers)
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


def test_emergency_snapshot_via_actual_settings_route_and_offline_reader(local, tmp_path):
    status, body, _ = local.call("GET", "/settings")
    assert status == 200 and b"href='/emergency'" in body
    status, body, _ = local.call("GET", emergency.ROUTE)
    assert status == 200 and "Review packet" in body.decode()
    status, body, _ = local.call("POST", emergency.REVIEW, {"instructions": NOTE})
    preview = Page(emergency.Reply(body, status))
    assert status == 200 and preview.snapshot == NOTE
    status, body, _ = local.call("POST", emergency.EXPORT, preview.form(emergency.EXPORT))
    exported = Page(emergency.Reply(body, status))
    assert status == 200 and exported.code
    status, body, headers = local.call("POST", emergency.DOWNLOAD, exported.form(emergency.DOWNLOAD))
    assert status == 200 and headers["Content-Type"] == "application/octet-stream"
    assert headers["Cache-Control"] == "no-store"
    destination = tmp_path / emergency.FILENAME
    destination.write_bytes(body)
    assert read_packet(destination, exported.code) == NOTE


def test_today_decision_route_recomputes_owner_assumptions_without_claiming_sources(local):
    status, body, _ = local.call("GET", "/today?view=records")
    assert status == 200 and b"href='/today/decision'" in body
    status, body, _ = local.call("GET", "/today/decision")
    assert status == 200 and b"No permitted evidence was supplied" in body
    form = moving()
    form.pop("monthly1_source")
    form["monthly1"] = "1100"
    status, body, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and b"14000.00 EUR" in body and b"10800.00 EUR" in body
    form["months"] = "24"
    status, body, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and b"27200.00 EUR" in body and b"21600.00 EUR" in body


class EnergyLink:
    def __init__(self):
        self.calls = []

    def fetch(self, path):
        self.calls.append(path)
        return report() if path == home.ENERGY_PATH else None


def test_house_energy_filters_read_existing_report_only(local):
    link = EnergyLink()
    local.site.core_link = link
    query = "/house?energy_meter=device%3Abed-heater&energy_from=2026-12-10&energy_to=2026-12-11&tariff=0.25&energy_tariff_source=December+invoice&energy_tariff_date=2026-12-01"
    status, body, _ = local.call("GET", query)
    assert status == 200 and b"1 kWh" in body and b"December invoice (2026-12-01)" in body
    assert link.calls.count(home.ENERGY_PATH) == 1
    assert link.calls.count(home.SCHEDULE_PATH) == 1
    assert body.count(b"name='tariff'") == 1
    assert b"Full report context (not the selected analysis)" in body
    assert b"Whole-home full-report days, not the current analysis filter" in body
    assert b"Estimate cost</button>" not in body
    # Change the single tariff workflow while preserving the original meter, range and reference.
    status, changed, _ = local.call("GET", query.replace("tariff=0.25", "tariff=0.35"))
    assert status == 200 and changed.count(b"name='tariff'") == 1
    assert b"value='device:bed-heater' selected" in changed
    assert b"name='energy_from' type='date' value='2026-12-10'" in changed
    assert b"name='energy_to' type='date' value='2026-12-11'" in changed
    assert b"December invoice (2026-12-01)" in changed
    assert b"Variable cost estimate: <strong>EUR 0.35" in changed


def test_news_route_explicit_local_feed_preview(local):
    link = Link()
    local.site.core_link = link
    status, body, _ = local.call("GET", "/news?topic=models")
    assert status == 200 and b"not live or verified news" in body
    status, body, _ = local.call("POST", "/news/preview", {"feed": NEWS_TEXT})
    assert status == 200 and b"Fixture announcement" in body and b"Fixture rumour" in body


def test_today_life_rewind_only_reads_the_explicitly_selected_periods(local):
    from test_life_rewind_sources import VALUES
    from test_life_rewind_sources import Link as RewindLink

    link = RewindLink()
    local.site.core_link = link
    status, body, _ = local.call("GET", "/today/rewind")
    assert status == 200 and b"No sources have been read" in body and not link.calls
    status, body, _ = local.call("GET", "/today/rewind?" + urlencode(VALUES))
    assert status == 200 and b"Lisbon" in body and b"Train" in body and b"Partial selection" in body
    assert b"Open recorded evidence" in body


def test_decision_selected_answer_source_is_rechecked_on_actual_route(local):
    from test_decision_evidence import PICK, Reader, draft

    class SourceLink(Reader):
        def post(self, path, body):
            return None

    link = SourceLink("Apartment offer\nMonthly rent: EUR 1100.00\nOne-off cost: EUR 450.00\nHours per month: 8")
    local.site.core_link = link
    status, body, _ = local.call("GET", "/source?task=task-moving1&n=0")
    assert status == 200 and b"Use this source in a decision comparison" in body
    url = "/today/decision?" + urlencode({"task": PICK.task_id, "n": PICK.index, "version": PICK.version})
    status, body, _ = local.call("GET", url)
    assert status == 200 and PICK.ref("monthly").encode() in body

    def catalogue_field(body):
        return unescape(re.search(r"name='citation_catalogue' value='([^']*)'", body.decode())[1])

    form = draft(PICK.ref("monthly"))
    form["citation_catalogue"] = catalogue_field(body)
    status, body, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and b"14000.00 EUR" in body and b"Source states: monthly rent" in body
    assert PICK.ref("upfront").encode() in body
    # Clear the chosen source: the explicitly picked catalogue survives even an
    # assumptions-only recomputation. No reading beyond the selected citation.
    form["monthly1_source"] = ""
    form["monthly1"] = "900"
    form["citation_catalogue"] = catalogue_field(body)
    before = len(link.calls)
    status, body, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and b"11600.00 EUR" in body
    assert len(link.calls) == before + 1 and PICK.ref("upfront").encode() in body
    form["upfront1"] = ""
    form["upfront1_source"] = PICK.ref("upfront")
    form["citation_catalogue"] = catalogue_field(body)
    before = len(link.calls)
    status, body, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and b"11250.00 EUR" in body and b"Source states: one-off cost" in body
    assert b"value='900'" in body and len(link.calls) == before + 1
    assert set(link.calls) == {(PICK.task_id, PICK.index)}
    link.version = "b" * 64
    status, body, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and b"selected source is unavailable" in body and b"11250.00 EUR" not in body and b"Previously selected source unavailable" in body


class PracticeContextLink:
    """Synthetic typed replies for a route-context regression; real signed coaching is tested separately."""

    task_id = "task-context-0001"

    def __init__(self):
        self.state = {"state": "idle"}

    def fetch(self, path):
        return self.state if path == practice.CORE_PATH else None

    def task(self, task_id, part):
        if task_id == self.task_id and part == "":
            return {"task_id": task_id, "state": "queued", "objective": "Original conversation marker", "checkpoint_step": "policy_checked"}
        return None

    def post(self, path, body):
        assert path == practice.CORE_PATH
        op = body["operation"]
        if op == "start":
            self.state = {
                "state": "active",
                "session": {
                    "session_id": "practice-context-fixture",
                    "revision": 1,
                    "setup": {"kind": body["kind"], "goal": body["goal"]},
                    "turns": [{"question": "Synthetic practice question.", "feedback": "", "draft_notes": "", "answer": "", "adjustment": "", "cited": []}],
                    "notes": "",
                    "selected_evidence": [],
                    "finished": False,
                },
            }
        elif op == "end":
            self.state = {"state": "idle"}
        else:
            assert body["session_id"] == self.state["session"]["session_id"] and body["revision"] == self.state["session"]["revision"]
            self.state["session"]["revision"] += 1
            if op == "notes":
                self.state["session"]["notes"] = body["notes"]
        return self.state


def _practice_fields(body: bytes, route: str) -> dict[str, str]:
    text = body.decode().split(f"action='{route}'>", 1)[1].split("</form>", 1)[0]
    return {name: unescape(value) for name, value in re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", text)}


def test_practice_form_round_trip_keeps_original_home_conversation(local):
    link = PracticeContextLink()
    local.site.core_link = link
    status, body, _ = local.call("GET", "/home?practice=1&task=" + link.task_id)
    assert status == 200 and b"Original conversation marker" in body
    fields = _practice_fields(body, practice.START)
    assert fields["home_task"] == link.task_id
    status, first, _ = local.call("POST", practice.START, {**fields, "kind": "interview", "goal": "Synthetic practice"})
    assert status == 200 and b"Original conversation marker" in first
    fields = _practice_fields(first, practice.REPLY)
    assert fields["home_task"] == link.task_id
    status, revised, _ = local.call("POST", practice.REPLY, {**fields, "answer": "My synthetic reply.", "adjustment": "Shorter"})
    assert status == 200 and b"Original conversation marker" in revised
    fields = _practice_fields(revised, practice.NOTES)
    assert fields["home_task"] == link.task_id
    status, noted, _ = local.call("POST", practice.NOTES, {**fields, "notes": "Synthetic preparation note"})
    assert status == 200 and b"Original conversation marker" in noted and b"Synthetic preparation note" in noted
    fields = _practice_fields(noted, practice.REPLY)
    status, malformed, _ = local.call("POST", practice.REPLY, {**fields, "revision": "not-an-integer", "answer": "No change"})
    assert status == 200 and b"Original conversation marker" in malformed and b"nothing changed" in malformed
    fields = _practice_fields(malformed, practice.END)
    assert fields["home_task"] == link.task_id
    status, ended, _ = local.call("POST", practice.END, fields)
    assert status == 200 and b"Original conversation marker" in ended and b"Start practice" in ended


def test_amountless_selection_is_not_silently_removed_or_saved_from_decision_route(local):
    from test_decision_evidence import PICK, Reader, draft

    link = Reader("Quote details are present but no supported labelled amount is stated.")
    local.site.core_link = link
    url = "/today/decision?" + urlencode({"task": PICK.task_id, "n": PICK.index, "version": PICK.version})
    status, initial, _ = local.call("GET", url)
    assert status == 200 and PICK.key().encode() in initial and b"selected source is unavailable" in initial
    form = draft("")
    form.update(monthly1="900", citation_catalogue=PICK.key())
    status, compared, _ = local.call("POST", "/today/decision", form)
    # UC-056: an unavailable selected source withholds every figure; only the reason and the selection remain.
    assert status == 200 and b"11600.00 EUR" not in compared and PICK.key().encode() in compared
    assert b"selected source is unavailable" in compared and b"/today/decision/remember" not in compared
    assert b"Decision outcome" not in compared
    # Another compare still retains the selected source and notice; the draft is not cleared.
    status, again, _ = local.call("POST", "/today/decision", form)
    assert status == 200 and PICK.key().encode() in again and b"/today/decision/remember" not in again and b"11600.00 EUR" not in again
    before = len(link.calls)
    status, removed, _ = local.call("POST", "/today/decision", {**form, "remove_citation": PICK.key()})
    assert status == 200 and PICK.key().encode() not in removed and len(link.calls) == before
    assert b"11600.00 EUR" in removed and b"/today/decision/remember" in removed and b"value='900'" in removed
