"""UC-038: a synthetic invoice that no payment covers reaches Today through the real Core socket as a typed AttentionList item. The item carries its own due_on, validates against the 1.1 schema, and Today places it on its due day in the fourteen-day strip. No payment is recorded and nothing is sent. Synthetic data only; no FakeLink."""

from __future__ import annotations

import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_core_link
from conftest import KEY
from test_domains import FINANCE
from test_operations_api import OpsWorld

from atlas_core import contracts
from atlas_core.records import InMemoryRecords
from atlas_core.rules import load_rules

INVOICE = "INVOICE 17\nFrom: Synthetic Energy\nAmount due: EUR 412.30\nDue date: 2030-01-05\n"
DUE = date(2030, 1, 5)


def _poll(world, core, kind):
    """Rounds of the Core's own watcher tick over the real socket: list and index the folder, then compare the complete index."""
    for _ in range(3):
        world.clock.now += timedelta(minutes=6)
        core._watched = None
        due = world.clock().replace(microsecond=0).isoformat()
        for _ in range(200):
            core.tick()
            looked = next(w for w in core.source_watch.listing()["watchers"] if w["watcher_id"] == kind)["last_poll_at"]
            if (looked or "") >= due and core.indexes[kind].coverage()["complete"]:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("the watcher did not look")


@pytest.fixture
def running(tmp_path):
    finance = InMemoryRecords("finance", FINANCE)
    world = OpsWorld(tmp_path, records={"finance": (finance, KEY + "fin")})
    world.clock.now = datetime(2029, 12, 20, 11, tzinfo=UTC)
    core = world.build()
    core.start()
    try:
        yield world, core, finance
    finally:
        core.close()
        world.close()


def test_a_typed_unpaid_invoice_item_validates_and_today_shows_it_on_its_due_day(running):
    world, core, finance = running
    kind = load_rules().document_index_source
    before = dict(finance.records)
    world.enable(core, kind)
    world.enable(core, "finance")
    core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
    _poll(world, core, kind)
    _poll(world, core, kind)  # the watcher's baseline: a file that arrives after it is the new invoice
    (world.docs / "bill.txt").write_text(INVOICE)
    _poll(world, core, kind)
    link = atlas_core_link.CoreLink(world.client())

    # The real Core socket serves the attention list; the typed item validates against the closed 1.1 schema.
    listing = link.fetch("/v1/attention")
    contracts.validate("AttentionList", listing, "1.1")
    (item,) = [i for i in listing["items"] if i["kind"] == "unpaid_invoice"]
    assert item["due_on"] == "2030-01-05" and item["priority"] == "normal" and item["area"] == "documents"
    assert set(item) == {"kind", "record_id", "title", "priority", "key", "due_on", "area"}
    assert "412.30" not in (core.config.data_dir / "obligations.json").read_text()

    # Today, on the invoice's due day, lists it in the fourteen-day strip under that day.
    world.clock.now = datetime(2030, 1, 5, 9, tzinfo=UTC)
    page = atlas_briefing_web.today_page(link, DUE).decode()
    assert "data-day='2030-01-05'" in page and "Synthetic Energy: EUR 412.30 due 2030-01-05" in page
    assert "aria-label='5 January: 1 listed'" in page
    assert "Nothing was paid or sent" in atlas_briefing_web.today_source(link, {"kind": ["documents"], "id": [item["record_id"]]}).decode()

    # No payment is recorded and nothing is sent.
    assert dict(finance.records) == before and world.sent == []


def test_the_typed_item_is_closed_and_due_on_belongs_to_unpaid_invoices_only(running):
    base = {
        "kind": "unpaid_invoice",
        "record_id": "doc-1",
        "title": "Synthetic Energy: EUR 412.30 due 2030-01-05",
        "priority": "normal",
        "key": "invoice:doc-1:0",
    }
    contracts.validate("AttentionList", {"items": [{**base, "due_on": "2030-01-05"}]}, "1.1")
    contracts.validate("AttentionList", {"items": [base]}, "1.1")  # due_on is optional
    for bad in (
        {**base, "due_on": "2030-1-5"},  # a calendar date only
        {**base, "due_on": "tomorrow"},
        {**base, "due_on": "2030-01-05", "note": "pay now"},  # no free-text field
        {**base, "kind": "possible_duplicate", "due_on": "2030-01-05"},  # only the invoice item carries a due day
    ):
        with pytest.raises(contracts.ContractError):
            contracts.validate("AttentionList", {"items": [bad]}, "1.1")
