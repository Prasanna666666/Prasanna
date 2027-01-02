"""UC-038: an opted-in documents watcher finds a new synthetic invoice and Today lists it only while no payment is recorded. Core and website, synthetic data."""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_core_link
from conftest import KEY
from test_domains import FINANCE, fin
from test_operations_api import OpsWorld

from atlas_core.briefing_inputs import Obligation, extract, unpaid
from atlas_core.finance_calc import Tx
from atlas_core.records import InMemoryRecords
from atlas_core.rules import load_rules

INVOICE = "INVOICE 17\nFrom: Synthetic Energy\nAmount due: EUR 412.30\nDue date: 2030-01-05\n"


def test_extraction_is_strict_and_one_payment_settles_one_invoice():
    item = extract(INVOICE)
    assert item is not None and (item.payee, str(item.amount), item.currency, item.due.isoformat()) == ("Synthetic Energy", "412.30", "EUR", "2030-01-05")
    assert extract(INVOICE + "Total due: 9.00 EUR\n") is None and extract(INVOICE.replace("2030-01-05", "2030-02-30")) is None
    assert extract(INVOICE.replace("INVOICE", "Letter")) is None
    paid = Tx("t1", "2029-12-30", item.amount, "expense", "bills", "synthetic  energy", "EUR")
    other = Obligation("Synthetic Energy", item.amount, "EUR", item.due)
    assert [i for i, _ in unpaid([("a", item), ("b", other)], [paid])] == ["b"]


def _poll(world, core, kind):
    """Cadence rounds of the Core's own tick: the first lists the folder and indexes it, the next compares the complete index."""
    for _ in range(3):
        world.clock.now += timedelta(minutes=6)
        core._watched = None
        due = world.clock().replace(microsecond=0).isoformat()
        for _ in range(200):  # the Core's own maintenance thread may hold the round: wait for this cadence's look and a complete index
            core.tick()
            looked = next(w for w in core.source_watch.listing()["watchers"] if w["watcher_id"] == kind)["last_poll_at"]
            if (looked or "") >= due and core.indexes[kind].coverage()["complete"]:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("the watcher did not look")


def test_a_new_invoice_during_quiet_hours_reaches_today_survives_restart_and_is_not_a_payment(tmp_path):
    """Core to Today for a new synthetic invoice that arrives at 23:30 (quiet hours 22:00 to 07:00): Today lists it, a restart keeps it once, and no payment is claimed."""
    finance = InMemoryRecords("finance", FINANCE)
    world = OpsWorld(tmp_path, records={"finance": (finance, KEY + "fin")})
    world.clock.now = datetime(2029, 12, 20, 23, 30, tzinfo=UTC)
    kind = load_rules().document_index_source
    core = world.build()
    core.start()
    try:
        world.enable(core, kind)
        world.enable(core, "finance")
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        _poll(world, core, kind)
        _poll(world, core, kind)

        def page() -> str:
            return atlas_briefing_web.today_page(atlas_core_link.CoreLink(world.client()), world.clock().date()).decode()

        (world.docs / "night.txt").write_text(INVOICE.replace("Energy", "Night Power"))
        _poll(world, core, kind)
        assert page().count("Synthetic Night Power: EUR 412.30 due 2030-01-05") == 1
        assert "Source: night.txt" in page()
        before = dict(finance.records)
        core.close()
        core = world.build()
        core.start()
        _poll(world, core, kind)
        assert page().count("Synthetic Night Power: EUR 412.30") == 1  # still there after a restart, once
        world.clock.now = datetime(2029, 12, 21, 8, 0, tzinfo=UTC)  # quiet hours over
        assert page().count("Synthetic Night Power: EUR 412.30") == 1
        assert dict(finance.records) == before and world.sent == []  # nothing paid, sent or written to the owner's records
    finally:
        core.close()
        world.close()


def test_a_new_invoice_reaches_today_once_survives_restart_and_leaves_when_paused_or_paid(tmp_path):
    finance = InMemoryRecords("finance", FINANCE)
    world = OpsWorld(tmp_path, records={"finance": (finance, KEY + "fin")})
    world.clock.now = datetime(2029, 12, 20, 11, tzinfo=UTC)
    kind = load_rules().document_index_source
    core = world.build()
    core.start()
    try:
        (world.docs / "old.txt").write_text(INVOICE.replace("Energy", "Before Opt-in"))
        world.enable(core, kind)
        world.enable(core, "finance")
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        _poll(world, core, kind)
        _poll(world, core, kind)
        link = atlas_core_link.CoreLink(world.client())

        def page() -> str:
            return atlas_briefing_web.today_page(atlas_core_link.CoreLink(world.client()), world.clock().date()).decode()

        assert "Invoice with no recorded payment" not in page()
        records = dict(finance.records)
        (world.docs / "new.txt").write_text(INVOICE)
        _poll(world, core, kind)
        shown = page()
        assert shown.count("Synthetic Energy: EUR 412.30 due 2030-01-05") == 1 and "Source: new.txt" in shown and "Before Opt-in" not in shown
        items = link.fetch("/v1/attention")["items"]
        ident = next(i["record_id"] for i in items if i["kind"] == "unpaid_invoice")
        assert "Nothing was paid or sent" in atlas_briefing_web.today_source(link, {"kind": ["documents"], "id": [ident]}).decode()
        assert "412.30" not in (core.config.data_dir / "obligations.json").read_text()
        assert dict(finance.records) == records and world.sent == []  # nothing was paid, sent or written to the owner's records

        core.source_watch.configure({"watcher_id": kind, "paused": True})
        assert "Synthetic Energy" not in page()
        core.source_watch.configure({"watcher_id": kind, "paused": False})
        core.close()
        core = world.build()
        core.start()
        _poll(world, core, kind)
        assert page().count("Synthetic Energy: EUR 412.30") == 1  # still there after a restart, once
        finance.put(fin("pay1", "2029-12-22", "412.30", "energy", merchant="Synthetic Energy"))
        assert "Synthetic Energy: EUR 412.30" not in page()  # a recorded payment settles it
        finance.remove("pay1")
        (world.docs / "while-off.txt").write_text(INVOICE.replace("Energy", "Water"))
        _poll(world, core, kind)
        assert "Synthetic Water: EUR 412.30" in page()
        (world.docs / "new.txt").unlink()
        assert "Synthetic Energy" not in page()
    finally:
        core.close()
        world.close()
