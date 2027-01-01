"""UC-058: the website's Radar page over a real Core with synthetic data: owner-approved interests, reasons and evidence, a prepared next step,
repeats and noise suppressed, correction, priority, pause and stop, and nothing acted on."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_radar_web as radar
from test_memory import MemoryWorld


def send(link, docs, path, **form):
    return radar.handle(path, form, link, docs).decode()


def _field(page, name):
    return re.search(rf"name='{name}' value='([^']+)'", page).group(1)


def test_an_approved_interest_surfaces_dated_evidence_once_and_obeys_correction_pause_and_stop(tmp_path):
    world = MemoryWorld(tmp_path)
    offer = "Data engineer opening in Utrecht, salary 70000 EUR, posted 2026-12-20."
    (world.docs / "job.txt").write_text(offer, encoding="utf-8")
    (world.docs / "copy.txt").write_text(offer, encoding="utf-8")  # a forwarded copy is not a second item
    (world.docs / "noise.txt").write_text("A recipe from an engineer about soup.", encoding="utf-8")
    (world.docs / "chef.txt").write_text("Pastry chef opening in Leiden.", encoding="utf-8")
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        world.enable(core, "documents")
        world.wait_indexed(core)
        state_dir = tmp_path / "site"
        state_dir.mkdir()
        page = radar.page(link, state_dir).decode()
        assert "No interest yet." in page and "Nothing needs a decision now." in page

        page = send(link, state_dir, "/radar/add", text="data engineer Utrecht")
        assert "Saved." in page and "Matches your interest &#x27;data engineer Utrecht&#x27;: found data, engineer, utrecht." in page
        assert page.count("<h3>") == 1 and "(New)" in page and "Date written in the passage: 2026-12-20." in page and "salary 70000 EUR" in page
        assert "Prepare a question to check it" in page and "/home?draft=Does+" in page
        assert "soup" not in page  # noise sharing one word is left out: by the search ranking, or counted as a weak match by the page
        key, memory_id = _field(page, "key"), _field(page, "memory_id")

        again = radar.page(link, state_dir).decode()  # a restart reads the same file and the same saved interest
        assert "(Listed before)" in again and "(New)" not in again
        page = send(link, state_dir, "/radar/item", key=key, mark="not_useful")
        assert "salary 70000" not in page and "marked done or not useful are hidden" in page

        page = send(link, state_dir, "/radar/correct", memory_id=memory_id, version="1", text="pastry chef Leiden")
        assert "Pastry chef opening in Leiden." in page and "data engineer Utrecht" not in page
        page = send(link, state_dir, "/radar/interest", memory_id=memory_id, set="high")
        assert "Active, high priority." in page

        page = send(link, state_dir, "/radar/pause", paused="yes")
        assert "Paused. Nothing is checked until you resume." in page and "Pastry chef opening" not in page
        (world.docs / "new.txt").write_text("Another pastry chef role in Leiden, 2027-01-05.", encoding="utf-8")
        core.indexes["documents"].scan()
        core.indexes["documents"].run(10)
        page = send(link, state_dir, "/radar/pause", paused="no")
        assert "Another pastry chef role" in page and "(New)" in page  # catch-up after the pause
        page = send(link, state_dir, "/radar/interest", memory_id=memory_id, set="stopped")
        assert "Stopped, high priority." in page and "pastry chef role" not in page

        stored = (state_dir / ".atlas-cache" / "radar.json").read_text(encoding="utf-8")
        assert "chef" not in stored and "Leiden" not in stored  # ids, hashes and flags only
        assert not world.sent  # nothing left this computer and nothing was acted on
    finally:
        world.close()


def test_bills_and_deadlines_come_from_the_briefing_and_watchers_with_one_card_each():
    class Link:
        def fetch(self, path):
            if path == radar.BRIEFING:
                items = [
                    {"id": "i1", "kind": "bill_due", "title": "Power bill 90 EUR", "priority": "urgent", "days_until": 1, "record_id": "b1"},
                    {"id": "i2", "kind": "deadline", "title": "Old listed item", "priority": "normal", "new": False, "record_id": "d1"},
                ]
                return {"latest": {"period": "2026-12-24", "sections": [{"area": "planned_bills", "items": items}]}}
            if path == radar.NOTIFICATIONS:
                rows = [
                    {"id": "n1", "kind": "bill_due", "record_id": "b1", "state": "unread"},
                    {"id": "n2", "kind": "source_changed", "record_id": "s1", "state": "unread"},
                ]
                return {"notifications": rows}
            return None

        def post(self, path, body):
            return {"items": []} if path == radar.SEARCH else None

    page = radar.page(Link(), Path("/nonexistent-radar-folder")).decode()
    assert page.count("<h3>") == 2 and "Power bill 90 EUR" in page and "Old listed item" not in page
    assert "urgent; 1 day(s)" in page and "Check the amount and due date before paying it yourself." in page and "Watched source changed" in page


def test_forms_are_checked_and_without_a_core_nothing_is_read(tmp_path):
    class Refusing:
        def fetch(self, path):
            return None

        def post(self, path, body):
            return None

    assert "Nothing changed." in send(Refusing(), tmp_path, "/radar/item", key="x", mark="done")
    assert "Not saved" in send(Refusing(), tmp_path, "/radar/add", text="the of a")
    assert "could not be read" in radar.page(Refusing(), tmp_path).decode()
    assert "not connected" in radar.page(None, tmp_path).decode()
