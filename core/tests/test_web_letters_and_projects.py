"""UC-025, WRK-01: the website's letter page and Home project status over a real Core with synthetic data."""

from __future__ import annotations

import html
import re
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_home_web
import atlas_letter_web
from test_operations_api import OpsWorld
from test_work_projects import Bridge

from atlas_core.connectors import MemorySecrets

TODAY = date(2026, 12, 20)
LETTER = """Synthetic Water Board
Our ref: SWB-2027/114
The annual permit charge is £1,240.50.
You must pay by 15 January 2027 to renew the <permit>.
"""


@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"work": Bridge()})
    yield w
    w.close()


def start(world):
    core = world.build()
    core.start()
    return core, atlas_core_link.CoreLink(world.client())


def post(link, path, form):
    return atlas_letter_web.handle(path, form, link, TODAY).decode()


def hidden(page):
    return {name: html.unescape(value) for name, value in re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", page)}


def test_a_letter_is_quoted_confirmed_into_a_local_record_and_drafted_without_sending(world):
    core, link = start(world)
    shown = post(link, "/letters/read", {"issuer": "Synthetic Water Board", "letter": LETTER})
    for text in ("SWB-2027/114", "GBP 1240.50", "2027-01-15", "You must pay by 15 January 2027", "not saved yet", "Cited line:"):
        assert text in shown
    assert "<permit>" not in shown and "&lt;permit&gt;" in shown
    assert not core.edits.in_domain("admin")  # reading saves nothing
    form = hidden(shown) | {"issuer": "Synthetic Water Board", "reference": "SWB-2027/114", "due_on": "2027-01-15"}
    saved = post(link, "/letters/confirm", form)
    assert "Record saved on this computer. Nothing was sent." in saved
    assert "Draft only. Nothing has been sent or submitted." in saved and "Amount GBP 1240.50" in saved
    (item,) = core.edits.in_domain("admin")
    record = item.record
    assert record.fields["reference"] == "SWB-2027/114" and record.fields["due_on"] == "2027-01-15" and record.fields["status"] == "open"
    assert f"(from record {record.record_id})" in saved and not world.sent
    post(link, "/letters/confirm", form)  # the same form sent twice saves once
    assert len(core.edits.in_domain("admin")) == 1
    renewal = post(link, "/letters/renewal", {"record_id": record.record_id, "last_on": "2026-01-31", "every_months": "1"})
    assert "Next renewal: 2026-12-31" in renewal and "11 days left" in renewal and "not saved" in renewal
    refused = post(link, "/letters/renewal", {"record_id": record.record_id, "last_on": "2030-01-01", "every_months": "1"})
    assert "No renewal date" in refused
    assert not world.sent


def test_an_ambiguous_date_is_left_for_the_owner_and_a_bad_form_saves_nothing(world):
    core, link = start(world)
    shown = post(link, "/letters/read", {"issuer": "Synthetic Office", "letter": "Please reply by 03/04/2027."})
    assert "ambiguous" in shown and "Deadline: none found." in shown and "name='due_on' value=''" in shown
    saved = post(link, "/letters/confirm", hidden(shown) | {"issuer": "Synthetic Office", "due_on": ""})
    assert "Missing: Reference, Deadline." in saved
    assert "due_on" not in core.edits.in_domain("admin")[0].record.fields
    bad = post(link, "/letters/confirm", hidden(shown) | {"issuer": "Synthetic Office", "nonce": "0" * 32, "due_on": "2027-02-30"})
    assert "not confirmed as saved" in bad
    assert "Nothing was saved" in post(link, "/letters/confirm", {"issuer": "x", "letter": "text", "nonce": "../x"})
    assert len(core.edits.in_domain("admin")) == 1


def test_without_a_core_a_letter_is_read_but_nothing_can_be_saved():
    shown = post(None, "/letters/read", {"issuer": "Synthetic", "letter": LETTER})
    assert "SWB-2027/114" in shown and "action='/letters/confirm'" not in shown
    assert "Nothing was saved" in post(None, "/letters/confirm", {})
    assert "href='/letters'>Read a letter</a>" in atlas_home_web.home_page(object()).decode()


def test_home_shows_the_connected_projects_with_partial_data_marked(world):
    _core, link = start(world)
    assert atlas_home_web.projects_panel(link.fetch(atlas_home_web.PROJECTS_PATH)) == ""  # nothing connected, nothing claimed
    world.client().post_json("/v1/connectors/work/connect", {"fields": {"address": "https://example.invalid", "token": "synthetic"}})
    panel = atlas_home_web.projects_panel(link.fetch(atlas_home_web.PROJECTS_PATH))
    assert "Partial list:" in panel and "Project alpha" in panel and "Stage: blocked. Date: not reported. Blocker: Awaiting review." in panel
    assert "Depends on: Project beta (active). Waiting on unfinished work." in panel
    assert "could not be read" in atlas_home_web.projects_panel({"state": "unavailable", "projects": [], "more": False})
