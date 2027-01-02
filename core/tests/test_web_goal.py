"""UC-004, UC-030, UC-L10, PRD 4.7: the website goal page over a real Core with synthetic data."""

from __future__ import annotations

import html
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_goal_web
import atlas_home_web
from test_operations_api import OpsWorld

from atlas_core.mail import InMemoryMailbox

TIMES = {"day": "2026-12-28", "start": "09:00", "end": "10:00", "zone": "Europe/Amsterdam"}
STEPS = {"title": "Synthetic boiler visit", "note_title": "Synthetic boiler note", "note_text": "- Ask for the <quote>\n- Confirm the date"} | TIMES


@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 20, 9, tzinfo=UTC)
    yield w
    w.close()


def start(world):
    core = world.build()
    core.start()
    return core, atlas_core_link.CoreLink(world.client())


def post(link, path, form):
    return atlas_goal_web.handle(path, form, link).decode()


def hidden(page):
    return {name: html.unescape(value) for name, value in re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", page)}


def records(core, domain):
    return [x.record.title for x in core.edits.in_domain(domain)]


def test_home_links_to_the_goal_page():
    assert "href='/goal'>Plan a goal</a>" not in atlas_home_web.home_page(object()).decode()  # Home is the chat only
    assert "Core is not connected" in atlas_goal_web.page(None).decode()


def test_a_vague_goal_asks_one_question_and_a_concrete_one_shows_sources_steps_checks_and_task_terms(world):
    core, link = start(world)
    vague = post(link, "/goal/preview", {"goal": "sort"})
    assert "One question first" in vague and "Nothing has been read yet." in vague
    assert vague.count("name='outcome'") == 1 and "Tasks that were run" not in vague and "Sources</h2>" not in vague
    denied = post(link, "/goal/preview", {"goal": "a deliverable for the project deadline"})
    assert "documents: denied" in denied and "mail: denied" in denied
    world.enable(core, "documents")
    page = post(link, "/goal/preview", {"goal": "sort", "outcome": "a deliverable for the project deadline"})
    assert "Write the deliverable and definition of done" in page
    assert "documents: partial no results" in page and "mail:" not in page  # only the connected source is asked
    assert "Checked outcomes" in page and "planned 1, ran 1" in page
    assert "Tasks that were run (2)" in page
    for term in ("Owner", "Objective", "Permitted sources", "Tools", "Budget", "Deadline", "Expected output", "Ends when"):
        assert f"<dt>{term}</dt>" in page
    assert "<dd>client-mac-0001</dd>" in page and "<dd>Find supporting records</dd>" in page and "result cancel or deadline" in page
    assert records(core, "calendar") == [] and records(core, "notes") == []


def test_conflicting_quotes_show_both_dated_passages_and_are_never_averaged(tmp_path):
    from test_app import MAIL_MESSAGE

    note = {**MAIL_MESSAGE, "subject": "Atlas invoice AB-317", "body": "Atlas invoice AB-317 quote total is EUR 495."}
    world = OpsWorld(tmp_path, mailbox=("mail", InMemoryMailbox([note])))
    try:
        (world.docs / "quote.txt").write_text("Atlas invoice AB-317 quote total is EUR 460.", encoding="utf-8")
        core = world.build()
        world.enable(core, "documents", "mail")
        for name in ("documents", "mail"):
            core.indexes[name].scan()
            core.indexes[name].run(100)
        core.start()
        link = atlas_core_link.CoreLink(world.client())
        page = post(link, "/goal/preview", {"goal": "Plan payment of Atlas invoice AB-317 quote total"})
        assert "Unresolved conflict: EUR" in page
        assert "<strong>EUR 460</strong> from documents, dated " in page and "<strong>EUR 495</strong> from mail, dated " in page
        assert "quote total is EUR 460." in page and "quote total is EUR 495." in page
        assert "Atlas has not established which source to trust" in page and "not averaged" in page
        assert "477" not in page and "Compare checked local evidence" in page
    finally:
        world.close()


def test_two_steps_are_reviewed_confirmed_and_reported_with_receipts(world):
    core, link = start(world)
    review = post(link, "/goal/review", STEPS)
    assert "Nothing has run yet." in review and "Add a calendar event" in review and "Add a note" in review
    assert review.count("it can be undone") == 2 and "2026-12-28T09:00:00+01:00" in review and "&lt;quote&gt;" in review
    assert records(core, "calendar") == [] and records(core, "notes") == []
    form = hidden(review)
    assert "Not confirmed, so nothing ran." in post(link, "/goal/run", form)
    changed = post(link, "/goal/run", {**form, "note_text": "changed after review", "confirm": "yes"})
    assert "The Core refused the run" in changed and records(core, "notes") == [] and records(core, "calendar") == []
    done = post(link, "/goal/run", {**form, "confirm": "yes"})
    assert "Run result: completed" in done and done.count(": Done</h3>") == 2
    assert len(re.findall(r"Receipt [0-9a-f]{16}: done, at ", done)) == 2 and done.count("undo available") == 2
    assert records(core, "calendar") == ["Synthetic boiler visit"] and records(core, "notes") == ["Synthetic boiler note"]
    post(link, "/goal/run", {**form, "confirm": "yes"})  # a resubmitted confirmation does not run the steps twice
    assert records(core, "calendar") == ["Synthetic boiler visit"] and records(core, "notes") == ["Synthetic boiler note"]
    assert world.sent == []


def test_the_link_sends_only_the_two_local_actions_and_bad_times_save_nothing(world):
    core, link = start(world)
    assert link.plan([{"action": "calendar.send_invitation", "payload": {"to": "alex@example.invalid"}}]) is None
    assert link.post("/v1/actions/plan/run", {"steps": [], "plan_id": "plan-" + "0" * 64}) is None
    for bad in ({"end": "08:00"}, {"start": "later"}, {"zone": "Nowhere/Land"}, {"note_text": " "}):
        assert "Nothing was saved." in post(link, "/goal/review", STEPS | bad)
    assert records(core, "calendar") == [] and world.sent == []
