"""Retention for Finance and Health records (GDPR Art. 5(1)(e), storage limitation). Off by default: nothing is erased. When the owner sets N days, a
daily tick erases a record whose date is more than N days old, through the same path as a manual erasure (store rows and derived index), and each
domain that erased something writes one content-free receipt line. Synthetic records only."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from conftest import KEY
from test_domains import HEALTH, DomainWorld
from test_restricted_erasure import OTHER, mentions

from atlas_core.errors import CoreError
from atlas_core.finance_calc import MONEY_DOMAIN
from atlas_core.health_calc import HEALTH_DOMAIN
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoredRecords

OLD_TITLE, RECENT_TITLE = "RETENTION_OLD_9137", "RETENTION_RECENT_4420"


@pytest.fixture
def restricted(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register(OTHER, world.key.public_key(), owner=False)
    finance = RecordStore(tmp_path / "finance.sqlite", KEY + "manual-finance", frozenset({"finance"}))
    health = RecordStore(tmp_path / "health.sqlite", KEY + "health-store", frozenset({"health"}))
    world.sources["finance"] = StoredRecords(finance, "finance")
    world.sources["health"] = StoredRecords(health, "health")
    core = world.build(edits_key=KEY + "edits")
    world.enable(core, "finance")
    world.enable(core, "health")
    try:
        yield world, core, finance, health
    finally:
        world.close()
        finance.close()
        health.close()


def day(world, core, days_ago: int) -> str:
    return (world.clock().astimezone(core.config.timezone).date() - timedelta(days=days_ago)).isoformat()


def finance_record(record_id: str, date: str, title: str) -> Record:
    return Record(record_id, MONEY_DOMAIN, date, title, {"amount": "12.00", "currency": "EUR", "kind": "expense", "category": "tea", "merchant": "Shop"})


def health_record(record_id: str, date: str, title: str) -> Record:
    reading = HEALTH[0]
    return Record(record_id, HEALTH_DOMAIN, date, title, dict(reading.fields))


def receipts(world) -> list[dict]:
    path = world.tmp / "core" / "record-retention-receipts.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def store_for(domain, finance, health):
    return finance if domain == MONEY_DOMAIN else health


def test_by_default_nothing_is_erased_however_old_the_record(restricted):
    world, core, finance, health = restricted
    finance.create(finance_record("ret-fin-old-0001", day(world, core, 900), OLD_TITLE))
    health.create(health_record("ret-hea-old-0001", day(world, core, 900), OLD_TITLE))

    assert core.record_retention() is None
    core._apply_record_retention()

    assert mentions(finance, OLD_TITLE) and mentions(health, OLD_TITLE)
    assert receipts(world) == []


def test_with_thirty_days_a_31_day_old_record_goes_and_a_29_day_old_one_stays(restricted):
    world, core, finance, health = restricted
    finance.create(finance_record("ret-fin-old-0003", day(world, core, 31), OLD_TITLE))
    finance.create(finance_record("ret-fin-new-0003", day(world, core, 29), RECENT_TITLE))
    health.create(health_record("ret-hea-old-0003", day(world, core, 31), OLD_TITLE))
    health.create(health_record("ret-hea-new-0003", day(world, core, 29), RECENT_TITLE))
    assert core.set_record_retention(30, lambda: True) == 30 and core.record_retention() == 30

    core._apply_record_retention()

    assert not mentions(finance, OLD_TITLE) and not mentions(health, OLD_TITLE)  # content gone from the rows and the history
    assert mentions(finance, RECENT_TITLE) and mentions(health, RECENT_TITLE)
    assert finance._conn.execute("SELECT COUNT(*) FROM erased_records").fetchone()[0] == 1  # the store's own receipt
    assert health._conn.execute("SELECT COUNT(*) FROM erased_records").fetchone()[0] == 1


def test_a_deletion_writes_a_content_free_receipt_per_domain(restricted):
    world, core, finance, health = restricted
    finance.create(finance_record("ret-fin-old-0002", day(world, core, 31), OLD_TITLE))
    health.create(health_record("ret-hea-old-0002", day(world, core, 31), OLD_TITLE))
    core.set_record_retention(30, lambda: True)

    core._apply_record_retention()

    lines = receipts(world)
    assert sorted((r["domain"], r["erased"], r["days"]) for r in lines) == sorted([(HEALTH_DOMAIN, 1, 30), (MONEY_DOMAIN, 1, 30)])
    raw = (world.tmp / "core" / "record-retention-receipts.jsonl").read_text()
    assert OLD_TITLE not in raw and "ret-fin-old-0002" not in raw and "ret-hea-old-0002" not in raw
    assert all(set(r) == {"at", "days", "domain", "erased"} for r in lines)


def test_the_tick_runs_once_a_day(restricted):
    world, core, finance, _ = restricted
    core.set_record_retention(30, lambda: True)
    core._apply_record_retention()  # today: nothing is old yet
    finance.create(finance_record("ret-fin-late-01", day(world, core, 31), OLD_TITLE))

    core._apply_record_retention()  # the same day: the tick has already run, so it is kept until tomorrow
    assert mentions(finance, OLD_TITLE)

    world.clock.advance(24 * 3600)
    core._apply_record_retention()
    assert not mentions(finance, OLD_TITLE)


def test_the_daily_tick_is_part_of_the_core_maintenance(restricted):
    world, core, finance, _ = restricted
    finance.create(finance_record("ret-fin-tick-01", day(world, core, 31), OLD_TITLE))
    core.set_record_retention(30, lambda: True)

    core.tick()

    assert not mentions(finance, OLD_TITLE)


def test_setting_refuses_anything_but_a_whole_number_of_days_in_range(restricted):
    _, core, _, _ = restricted
    for value in (0, -1, 3651, True, False, "30", 30.5):
        with pytest.raises(CoreError) as refused:
            core.set_record_retention(value, lambda: True)
        assert refused.value.code == "invalid_request", value
    assert core.record_retention() is None


def test_the_setting_is_kept_in_the_encrypted_records_store_and_can_be_switched_off(restricted):
    world, core, finance, _ = restricted
    core.set_record_retention(365, lambda: True)
    assert core.edits.household("record_retention") == (1, {"days": 365})  # the owner's settings store, one document
    assert core.set_record_retention(None, lambda: True) is None and core.record_retention() is None
    finance.create(finance_record("ret-fin-keep-01", day(world, core, 900), OLD_TITLE))
    core._apply_record_retention()
    assert mentions(finance, OLD_TITLE)
