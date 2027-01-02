"""FIN-02, FIN-05 and TRV-02: the website's watcher notice, portfolio panel and booking preview over a real Core, synthetic data only."""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_finance_web
import atlas_travel_web
import pytest
from conftest import KEY
from test_booking_quote import OFFER, Quoted
from test_domains import DomainWorld
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets
from atlas_core.recordstore import RecordStore, StoredRecords

TODAY = date(2026, 12, 14)


@pytest.fixture
def site(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 14, 11, tzinfo=UTC)
    store = RecordStore(tmp_path / "finance.sqlite", KEY + "web-panels", frozenset({"finance"}))
    world.sources["finance"] = StoredRecords(store, "finance")
    core = world.build()
    core.start()
    try:
        world.enable(core, "finance")
        yield world, core, atlas_core_link.CoreLink(world.client())
    finally:
        world.close()
        store.close()


def post_form(link, path: str, form: dict[str, str]) -> str:
    status, body = atlas_finance_web.handle(path, form, link.post, link.fetch, today=TODAY, panels=link.fetch)
    assert status == 200
    return body.decode()


def finance(link) -> str:
    return atlas_finance_web.finance_screen(link.fetch, can_write=True, panels=link.fetch).decode()


def test_an_unusual_expense_gives_one_notice_and_a_repeated_check_adds_none(site):
    _, core, link = site
    for number, (day, amount) in enumerate((("01", "10.00"), ("02", "11.00"), ("03", "12.00"), ("14", "987.65")), 1):
        entry = {
            "id": f"manual-fin-00000000-0000-0000-0000-00000000000{number}",
            "date": f"2026-12-{day}",
            "amount": amount,
            "currency": "EUR",
            "kind": "expense",
            "category": "household",
            "description": "Synthetic payee",
        }
        assert "Saved." in post_form(link, "/finance/entry", entry)
    core.watch()
    notice = atlas_finance_web.watch_notice(link.fetch)
    assert notice.count("Unusual spending") == 1 and "987.65" not in notice and "Synthetic payee" not in notice
    assert finance(link).count("Unusual spending") == 1
    core.watch()
    assert atlas_finance_web.watch_notice(link.fetch) == notice and finance(link).count("Unusual spending") == 1
    core.designation.withdraw("finance", "withdraw-before-notice-is-shown")
    assert atlas_finance_web.watch_notice(link.fetch) == ""


def position(number: int, account: str, instrument: str, currency: str, value: int) -> dict:
    return {
        "position_id": f"lot-{number}",
        "account_id": account,
        "pie_id": "pie",
        "instrument_id": instrument,
        "currency": currency,
        "value_minor": value,
    }


SNAPSHOT = {
    "version": 1,
    "priced_on": "2026-12-12",
    "positions": [
        position(1, "broker-a", "FUND-A", "EUR", 7500),
        position(2, "broker-a", "FUND-B", "EUR", 2500),
        position(3, "broker-a", "FUND-A", "USD", 400),
        position(4, "broker-b", "FUND-A", "EUR", 1001),
    ],
}


def save_form(page: str) -> dict[str, str]:
    return {name: html.unescape(value) for name, value in re.findall(r"<input type='hidden' name='(document|digest|revision)' value='([^']*)'>", page)}


def test_the_snapshot_is_previewed_by_account_and_currency_saved_only_on_request_and_kept(site):
    _, _, link = site
    assert "No snapshot is saved." in finance(link)
    page = post_form(link, "/finance/portfolio/preview", {"snapshot": json.dumps(SNAPSHOT)})
    assert "Preview: not saved yet" in page and "No snapshot is saved." in page
    for heading in ("broker-a, EUR: total 10000", "broker-a, USD: total 400", "broker-b, EUR: total 1001"):
        assert f"Account {heading}" in page
    assert "<td>FUND-A</td><td>7500</td><td>75.00%</td>" in page and "<td>FUND-B</td><td>2500</td><td>25.00%</td>" in page
    assert "<td>EUR</td><td>11001</td>" in page and "<td>USD</td><td>400</td>" in page
    assert link.fetch("/v1/finance/portfolio/saved") == {"revision": 0, "preview": None}
    reviewed = save_form(page)
    assert "Snapshot saved." in post_form(link, "/finance/portfolio/save", reviewed)
    reloaded = finance(link)
    assert "Saved snapshot" in reloaded and "Account broker-b, EUR: total 1001" in reloaded and "Preview: not saved yet" not in reloaded
    assert "Not saved" in post_form(link, "/finance/portfolio/save", reviewed)  # the revision it was reviewed against is gone


def test_a_changed_or_invalid_snapshot_is_not_saved(site):
    _, core, link = site
    reviewed = save_form(post_form(link, "/finance/portfolio/preview", {"snapshot": json.dumps(SNAPSHOT)}))
    changed = reviewed["document"].replace("7500", "7600")
    assert "Not saved" in post_form(link, "/finance/portfolio/save", {**reviewed, "document": changed})
    for bad in ("not json", '{"version": 1, "version": 1, "priced_on": "2026-12-12", "positions": []}'):
        assert "not valid" in post_form(link, "/finance/portfolio/preview", {"snapshot": bad})
    assert link.fetch("/v1/finance/portfolio/saved")["revision"] == 0
    core.designation.withdraw("finance", "withdraw-before-save")
    assert "Not saved" in post_form(link, "/finance/portfolio/save", reviewed)


def test_the_booking_preview_shows_the_exact_terms_and_never_books(tmp_path):
    adapter = Quoted()  # its act() fails the test, so nothing can have been booked
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"travel": adapter})
    world.clock.now = datetime(2026, 12, 14, 18, tzinfo=UTC)
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())

        def preview(quote_id: str) -> str:
            status, body = atlas_travel_web.booking(link.post, {"quote_id": quote_id})
            assert status == 200
            return body.decode()

        assert "No travel provider is connected" in preview("test-trip") and adapter.reads == 0
        core.connectors.link("travel", {"address": "https://synthetic.invalid", "token": "fixture"})
        page = preview("test-trip")
        for shown in (OFFER["itinerary"], "36000 EUR", "6000 EUR", "Refundable", "2026-12-14T20:00:00+00:00", "2026-12-14T19:00:00+00:00"):
            assert shown in page
        assert "Nothing was booked or paid." in page and re.findall(r"action='(/travel/[^']*)'", page) == ["/travel/compare", "/travel/booking-preview"]
        assert "no offer with that quote ID" in preview("another-trip")
        refused = preview("<img src=x>")
        assert "not valid" in refused and "<img src=x>" not in refused
        world.clock.now = datetime(2026, 12, 14, 21, tzinfo=UTC)
        assert "expired" in preview("test-trip")
    finally:
        world.close()
