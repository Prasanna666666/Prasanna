"""UC-L23: the website's duplicate confirmation over a real Core and encrypted Finance store, synthetic records only."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_finance_web
import pytest
from conftest import KEY
from test_domains import DomainWorld

from atlas_core.recordstore import RecordStore, StoredRecords

IDS = [f"manual-fin-00000000-0000-0000-0000-00000000000{n}" for n in (1, 2, 3)]
FIRST, SECOND, THIRD = IDS


def entry(identity: str, amount: str = "42.50") -> dict[str, str]:
    return {
        "id": identity,
        "date": "2026-10-12",
        "amount": amount,
        "currency": "EUR",
        "kind": "expense",
        "category": "groceries",
        "description": "Synthetic Market",
    }


@pytest.fixture
def site(tmp_path):
    world = DomainWorld(tmp_path)
    store = RecordStore(tmp_path / "finance.sqlite", KEY + "web-duplicates", frozenset({"finance"}))
    world.sources["finance"] = StoredRecords(store, "finance")
    core = world.build()
    core.start()
    try:
        world.enable(core, "finance")
        link = atlas_core_link.CoreLink(world.client())
        for identity in IDS:
            assert "Saved." in post_form(link, "/finance/entry", entry(identity))
        yield world, core, link, store
    finally:
        world.close()
        store.close()


def post_form(link, path: str, form: dict[str, str]) -> str:
    status, body = atlas_finance_web.handle(path, form, link.post, link.fetch)
    assert status == 200
    return body.decode()


def reload(link) -> tuple[dict, str]:
    summary = atlas_finance_web.finance_summary(link.fetch)
    return summary, atlas_finance_web.finance_page(summary, can_write=True).decode()


def test_one_confirmed_pair_is_counted_once_and_all_three_records_stay(site):
    _, _, link, store = site
    summary, page = reload(link)
    assert summary["latest"]["total"] == "127.50" and "127.50" in page
    assert summary["possible_duplicates"] == [IDS] and "Confirm duplicate" in page and "Confirmed duplicates" not in page
    done = post_form(link, "/finance/duplicate", {"id": SECOND, "original": FIRST})
    assert "Duplicate confirmed." in done
    summary, page = reload(link)
    assert summary["latest"]["total"] == "85.00" and "85.00" in page and "127.50" not in page
    assert summary["transaction_count"] == 2
    assert {s.record.record_id for s in store.in_domain("finance")} == set(IDS)
    assert "Confirmed duplicates" in page and f"(record {SECOND}) is a confirmed repeat of " in page and f"(record {FIRST})" in page
    assert summary["possible_duplicates"] == [[FIRST, THIRD]]  # the third purchase is genuine and still counted
    again = post_form(link, "/finance/duplicate", {"id": SECOND, "original": FIRST})
    assert "Duplicate confirmed." in again and reload(link)[0]["latest"]["total"] == "85.00"  # recalculated once only
    assert "Already saved" in post_form(link, "/finance/entry", entry(SECOND))  # a retried entry is not a different record


def test_refusals_change_nothing_and_the_mark_can_be_taken_back(site):
    _, _, link, _ = site
    other = "manual-fin-00000000-0000-0000-0000-000000000009"
    assert "Saved." in post_form(link, "/finance/entry", entry(other, "9.00"))
    assert "Not changed" in post_form(link, "/finance/duplicate", {"id": other, "original": FIRST})  # amounts differ
    assert "Choose two different records" in post_form(link, "/finance/duplicate", {"id": FIRST, "original": FIRST})
    assert "Duplicate confirmed." in post_form(link, "/finance/duplicate", {"id": SECOND, "original": FIRST})
    assert "Not changed" in post_form(link, "/finance/duplicate", {"id": FIRST, "original": THIRD})  # an original cannot become a repeat
    assert "Not changed" in post_form(link, "/finance/duplicate", {"id": THIRD, "original": SECOND})  # no chain of repeats
    assert "Not removed" in post_form(link, "/finance/remove", {"id": FIRST})  # the original of a kept repeat stays
    assert reload(link)[0]["latest"]["total"] == "94.00"
    assert "counted again" in post_form(link, "/finance/duplicate/clear", {"id": SECOND})
    assert reload(link)[0]["latest"]["total"] == "136.50"
    assert "Removed." in post_form(link, "/finance/remove", {"id": SECOND})  # a mark and its undo leave the owner entry removable


def test_the_mark_needs_the_current_finance_grant(site):
    _, core, link, store = site
    core.designation.withdraw("finance", "withdraw-before-duplicate-confirmation")
    assert "Not changed" in post_form(link, "/finance/duplicate", {"id": SECOND, "original": FIRST})
    assert all("duplicate_of" not in s.record.fields for s in store.in_domain("finance"))


def test_reimporting_a_statement_after_a_mark_adds_nothing(site):
    _, _, link, _ = site
    row = "date,amount,description\n2026-10-14,-7.00,Synthetic Cafe\n2026-10-14,-7.00,Synthetic Cafe\n"
    import base64

    form = {
        "format": "csv",
        "content_base64": base64.b64encode(row.encode()).decode(),
        "account": "synthetic",
        "currency": "EUR",
        "date_order": "iso",
    }
    assert "Added: 2" in post_form(link, "/finance/bank-statement", form)
    pair = next(g for g in reload(link)[0]["possible_duplicates"] if not g[0].startswith("manual-"))
    assert "Duplicate confirmed." in post_form(link, "/finance/duplicate", {"id": pair[1], "original": pair[0]})
    assert "Already saved: 2" in post_form(link, "/finance/bank-statement", form)
    assert reload(link)[0]["transaction_count"] == 4
