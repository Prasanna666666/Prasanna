"""UC-023, UC-017 and PRD-O02 as ordinary website workflows over a real Core, through the real handler on a real socket. SYNTHETIC data only."""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_home_web
import atlas_web
from conftest import KEY
from test_domains import DomainWorld
from test_web_briefing import schedule_form, send, start, wait_for, world_at
from test_web_compare_and_filters import Website

from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoredRecords

WASHERS = {
    "currency": "GBP",
    "years": "5",
    "name1": "Washer A",
    "price1": "499",
    "running1": "60",
    "resale1": "50",
    "warranty1": "24",
    "warranty_source1": "synthetic warranty card A",
    "repairability1": "7",
    "repairability_source1": "synthetic repair index",
    "quality1": "8",
    "quality_source1": "synthetic lab test",
    "name2": "Washer B",
    "price2": "399.00",
    "running2": "95",
    "resale2": "0",
    "warranty2": "12",
    "repairability2": "4",
    "quality2": "7",
    "name3": "Washer C",
    "price3": "599",
    "running3": "40",
    "resale3": "",
    "warranty3": "60",
    "quality3": "8",
}


def _rows(page: str) -> list[list[str]]:
    return [re.findall(r"<td>(.*?)</td>", row) for row in re.findall(r"<tr>(.*?)</tr>", page) if "<td>" in row]


def _hidden(page: str) -> dict[str, str]:
    return {name: html.unescape(value) for name, value in re.findall(r"<input type='hidden' name='([a-z_]+)' value='([^']*)'>", page)}


def test_the_five_year_comparison_ranks_known_totals_and_leaves_a_missing_resale_unranked(tmp_path):
    web = Website(tmp_path, atlas_core_link.CoreLink(None))  # type: ignore[arg-type]
    web.site.core_link = web.site.core_fetch = web.site.core_post = None  # a comparison needs no Core and reads nothing
    try:
        assert "href='/purchases'" in web.call("GET", "/home")
        assert "Compare options" in web.call("GET", "/purchases")
        page = web.call("POST", "/purchases/compare", WASHERS)
        first, second, third = _rows(page)
        assert first[:3] == ["1", "Washer A", "749.00"] and second[:3] == ["2", "Washer B", "874.00"]
        assert third[:3] == ["unranked", "Washer C", "unknown"] and "resale minor" in third[-1]
        for source in ("synthetic warranty card A", "synthetic repair index", "synthetic lab test"):
            assert f"Source: {source}" in first[6] + first[7] + first[8]
        assert "Source: not given" in second[6]
        assert "lowest total: Washer A" in page
        for bad in ({"years": "0"}, {"price1": "about 499"}, {"currency": "pounds"}, {"name2": "", "name3": ""}):
            assert "Nothing was compared" in web.call("POST", "/purchases/compare", WASHERS | bad)
        assert "<script>x" not in web.call("POST", "/purchases/compare", WASHERS | {"name1": "<script>x</script>"})
    finally:
        web.close()


def test_purchase_dates_are_reviewed_saved_to_the_inventory_once_and_reach_the_briefing(tmp_path):
    world = world_at(tmp_path)
    web = None
    try:
        world.clock.now = datetime(2026, 4, 7, 12, 0, tzinfo=UTC)
        core, link = start(world)
        web = Website(world.docs, link)
        form = {"item": "Washer A", "bought_on": "2026-03-10", "return_days": "30", "warranty_months": "24"}
        review = web.call("POST", "/purchases/dates", form)
        assert "Return by: 2026-04-09" in review and "Warranty until: 2028-03-10" in review and "Nothing is saved yet" in review
        assert core.edits.in_domain("inventory") == []  # the review writes nothing
        clamped = web.call("POST", "/purchases/dates", form | {"bought_on": "2026-01-31", "warranty_months": "1"})
        assert "Warranty until: 2026-02-28" in clamped and "month's last day" in clamped
        assert "Nothing was worked out" in web.call("POST", "/purchases/dates", form | {"bought_on": "2026-02-30"})

        confirmed = _hidden(review)
        assert "Saved Washer A to your inventory." in web.call("POST", "/purchases/save", confirmed)
        web.call("POST", "/purchases/save", confirmed)  # the same reviewed form again adds nothing
        (saved,) = core.edits.in_domain("inventory")
        assert saved.record.title == "Washer A"
        assert dict(saved.record.fields) == {"return_by": "2026-04-09", "warranty_until": "2028-03-10", "ownership_status": "owned"}
        assert "Not saved" in web.call("POST", "/purchases/save", confirmed | {"nonce": "x"})

        world.clock.now = datetime(2026, 4, 8, 12, 0, tzinfo=UTC)
        assert "Briefing saved." in send(link, "/briefing/schedule", **schedule_form(areas=("deadlines",)))
        world.clock.advance(1800)
        wait_for(lambda: link.fetch("/v1/briefing")["latest"])
        assert "Return by 2026-04-09: Washer A, tomorrow" in web.call("GET", "/home")
    finally:
        if web is not None:
            web.close()
        world.close()


def _money(rid: str, day: str, amount: str, kind: str, merchant: str, currency: str = "EUR", **extra: str) -> Record:
    fields = {"amount": amount, "currency": currency, "kind": kind, "category": "household", "merchant": merchant, **extra}
    return Record(rid, "finance", day, f"Synthetic {kind} {rid}", fields)


LEDGER = [
    _money("g1", "2026-10-05", "40.00", "expense", "Synthetic Gym"),
    _money("g2", "2026-11-05", "40.00", "expense", "Synthetic Gym"),
    _money("g3", "2026-12-05", "40.00", "expense", "Synthetic Gym"),
    _money("i1", "2026-12-01", "100.00", "income", "Synthetic Employer"),
    _money("u1", "2026-12-03", "15.00", "expense", "Synthetic Shop", "USD"),
    _money("st1", "2026-12-31", "260.00", "statement", "Synthetic Bank", period_start="2026-12-01", period_end="2026-12-31", opening="200.00"),
]


def _position(number: int, account: str, currency: str, value: int) -> dict:
    return {"position_id": f"lot-{number}", "account_id": account, "pie_id": "main", "instrument_id": "FUND-A", "currency": currency, "value_minor": value}


def test_the_finance_page_shows_balances_recurring_bills_and_exposure_with_sources_per_currency(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    store = RecordStore(tmp_path / "finance.sqlite", KEY + "web-money", frozenset({"finance"}))
    for record in LEDGER:
        store.create(record)
    world.sources["finance"] = StoredRecords(store, "finance")
    web = None
    try:
        core = world.build()
        core.start()
        world.enable(core, "finance")
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        page = web.call("GET", "/finance")
        assert "Opening 200.00 + income 100.00 - expenses 40.00 = 260.00. Stated closing 260.00, difference 0.00." in page
        assert "Statement record: st1." in page and "Records used: i1, g3." in page
        assert "Recurring charges" in page and "merchant: Synthetic Gym" in page and "months: 3" in page
        assert "<td>currency: EUR</td><td>month: 2026-12</td><td>income: 100.00</td><td>expense: 40.00</td><td>net: 60.00</td>" in page
        assert "<td>currency: USD</td><td>month: 2026-12</td><td>income: 0.00</td><td>expense: 15.00</td><td>net: -15.00</td>" in page

        snapshot = {"version": 1, "priced_on": "2026-12-12", "positions": [_position(1, "broker-a", "EUR", 700), _position(2, "broker-b", "EUR", 300)]}
        snapshot["positions"].append(_position(3, "broker-a", "USD", 50))
        preview = web.call("POST", "/finance/portfolio/preview", {"snapshot": json.dumps(snapshot)})
        assert "Exposure by instrument and currency" in preview
        assert "<td>FUND-A</td><td>EUR</td><td>1000</td><td>broker-a / main / lot-1; broker-b / main / lot-2</td>" in preview
        assert "<td>FUND-A</td><td>USD</td><td>50</td><td>broker-a / main / lot-3</td>" in preview
    finally:
        if web is not None:
            web.close()
        world.close()
        store.close()


def test_finance_and_health_asks_are_separate_cite_exactly_and_need_their_own_grant(tmp_path):
    world = DomainWorld(tmp_path)
    world.runtime.scripts["money"] = {"mode": "honest_all", "lang": "en", "answer": "The rent was 900.00 EUR.", "quotes": ["900.00"]}
    world.runtime.scripts["pulse"] = {"mode": "honest_all", "lang": "en", "answer": "The resting heart rate was 58 bpm.", "quotes": ["58 bpm"]}
    web = None
    try:
        core = world.build()
        core.start()
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        money = {"question": "What was the rent?", "lines": "2026-12-05 Synthetic rent 900.00 EUR\n"}
        pulse = {"question": "What was my resting heart rate?", "lines": "2026-12-10 Synthetic resting heart rate 58 bpm"}
        world.runtime.current = "money"
        refused = web.call("POST", "/finance/ask", money)
        assert "The Core did not answer: the Finance grant may be off" in refused and "exact quote" not in refused

        world.enable(core, "finance")
        assert "Ask about Finance lines" in web.call("GET", "/finance")
        answered = web.call("POST", "/finance/ask", money)
        assert "<h2>Finance answer</h2>" in answered and "The rent was 900.00 EUR." in answered
        assert "Finance source, exact quote: <span class='quote'>900.00</span>" in answered
        assert "Health source" not in answered
        world.runtime.current = "pulse"
        assert "the Health grant may be off" in web.call("POST", "/health/ask", pulse)  # the Finance grant never opens Health

        world.enable(core, "health")
        assert "Ask about Health lines" in web.call("GET", "/health")
        answered = web.call("POST", "/health/ask", pulse)
        assert "<h2>Health answer</h2>" in answered and "Health source, exact quote: <span class='quote'>58 bpm</span>" in answered
        assert "Finance source" not in answered
        for bad in ({"lines": " "}, {"lines": "x" * 401}, {"question": ""}):
            assert "Nothing was asked" in web.call("POST", "/health/ask", pulse | bad)
        core.designation.withdraw("health", "withdraw-before-ask")
        assert "the Health grant may be off" in web.call("POST", "/health/ask", pulse)
        assert not core.tasks.ids_in(("queued", "running", "completed", "failed"))  # an Ask here saves no task
    finally:
        if web is not None:
            web.close()
        world.close()


def test_the_website_link_sends_only_the_reviewed_inventory_create_by_name():
    sent = []

    class Client:
        def post_json(self, path, body):
            sent.append((path, body["action"]))
            return {"status": "done"}

    atlas_core_link.CoreLink(Client()).inventory_create({"id": "purchase-x"}, "purchase-save-x")  # type: ignore[arg-type]
    assert sent == [("/v1/actions", "inventory.create")]
    assert atlas_home_web.PURCHASE_PATHS.isdisjoint(atlas_web.HEALTH_CORE_PATHS)
