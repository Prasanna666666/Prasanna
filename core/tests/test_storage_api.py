"""UC-044 and UC-L24, owner-visible: the storage view over the signed API 1.1 (sizes by category, free space, pressure, what Atlas does about it) and a
content-free attention item while the disk is low or critical on space. Synthetic data and a fake disk only."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from test_client import atlas_client
from test_operations_api import OpsWorld, _engine

from atlas_core import contracts
from atlas_core.storage import GIB, NEVER, report, status
from atlas_core.watchers import Notifier, push_payload, storage_pressure

pytestmark = pytest.mark.criterion(15)

FREE = {"ok": 500 * GIB, "low": 50 * GIB, "critical": 1 * GIB}  # of a 1000 GiB disk: low is below 10%, critical below 3% and 2 GiB


@pytest.fixture
def disk():
    return {"free": FREE["ok"]}


@pytest.fixture
def world(tmp_path, disk):
    w = OpsWorld(tmp_path, disk_usage=lambda path: (1000 * GIB, 1000 * GIB - disk["free"], disk["free"]))
    core = w.build()
    core.start()
    yield w
    w.close()


def test_the_storage_view_names_sizes_by_category_free_space_pressure_and_what_atlas_does_and_never_does(tmp_path):
    data = tmp_path / "core"
    data.mkdir()
    (data / "tasks.db").write_bytes(b"t" * 100)
    (data / "documents.db").write_bytes(b"d" * 300)
    for level, free in FREE.items():
        view = status(report(data, budget_bytes=200, usage=lambda path, free=free: (1000 * GIB, 1000 * GIB - free, free)))
        contracts.validate("StorageStatus", view, "1.1")
        assert view["pressure"] == level and view["free_bytes"] == free and view["total_bytes"] == 1000 * GIB
        sizes = {c["category"]: c["bytes"] for c in view["categories"]}
        assert sizes["tasks"] == 100 and sizes["indexes"] == 300 and view["over_budget"] is True and view["budget_bytes"] == 200
        assert view["never"] == list(NEVER) and not set(view["doing"]) & set(NEVER)  # pressure pauses derived work; it never deletes
    assert status(report(data, usage=lambda path: (1000 * GIB, 0, FREE["critical"])))["doing"] == [
        "tell_owner",
        "pause_cache_rebuilds",
        "pause_index_growth",
        "refuse_new_backups_here",
    ]


def test_the_storage_contract_is_strict_and_carries_no_free_text(tmp_path):
    view = status(report(tmp_path, usage=lambda path: (1000 * GIB, 0, FREE["low"])))
    for bad in (
        {**view, "note": "free some space"},  # no extra field
        {**view, "pressure": "very_low"},  # levels are a closed list
        {**view, "doing": ["delete_original"]},  # nothing in the view may say Atlas deletes
        {**view, "categories": [{"category": "/Users/someone/Library", "bytes": 1}]},  # a category is a code, never a path
    ):
        with pytest.raises(contracts.ContractError):
            contracts.validate("StorageStatus", bad, "1.1")


def test_the_owner_reads_the_storage_view_over_the_signed_api_and_a_paired_device_is_refused(world, disk):
    disk["free"] = FREE["critical"]
    view = world.client().storage()
    contracts.validate("StorageStatus", view, "1.1")
    assert view["pressure"] == "critical" and "pause_index_growth" in view["doing"] and view["free_bytes"] == FREE["critical"]
    assert {c["category"] for c in view["categories"]} >= {"tasks", "indexes", "owner_edits", "models"}
    with pytest.raises(atlas_client.ClientError) as e:
        world.device().storage()
    assert e.value.code == "forbidden"


def test_storage_shows_only_atlas_bundles_in_the_configured_backup_folder(tmp_path):
    world = OpsWorld(tmp_path)
    world.extra["backups"] = _engine(tmp_path / "core", world.clock)
    world.build().start()
    try:
        owner = world.client()
        folder = tmp_path / "external"
        folder.mkdir()
        bundle = folder / "atlas-backup-20261129T150000Z"
        bundle.mkdir()
        (bundle / "manifest.json").write_bytes(b"synthetic")
        (bundle / "tasks.db").write_bytes(b"sample")
        (folder / "owner-document.txt").write_bytes(b"unrelated")
        (bundle / "link").symlink_to(folder / "owner-document.txt")
        owner.set_backup(destination=str(folder))

        view = owner.storage()
        contracts.validate("StorageStatus", view, "1.1")
        assert {entry["category"]: entry["bytes"] for entry in view["categories"]}["backups"] == len(b"syntheticsample")

        folder.rename(tmp_path / "disconnected")
        assert "backups" not in {entry["category"] for entry in owner.storage()["categories"]}
    finally:
        world.close()


def test_a_storage_pressure_notification_carries_only_its_kind_and_level():
    now = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    assert storage_pressure("ok", now) == []
    (low,) = storage_pressure("low", now)
    (critical,) = storage_pressure("critical", now)
    assert push_payload(critical) == {"k": "storage_pressure", "id": "critical"} and push_payload(low) == {"k": "storage_pressure", "id": "low"}
    assert (low.priority, critical.priority) == ("normal", "urgent") and critical.suggested_action is None  # it names no action: Atlas only pauses
    sent = []
    notifier = Notifier(sent.append, clock=lambda: now)
    assert notifier.offer(critical) == "delivered" and notifier.offer(storage_pressure("critical", now)[0]) == "duplicate"  # once, not every round


def test_low_or_critical_space_adds_one_content_free_attention_item_first_and_room_removes_it(world, disk):
    owner = world.client()
    assert owner.attention() == []
    start, end = "2026-10-20T09:00:00+00:00", "2026-10-20T10:00:00+00:00"
    for rid, title in (("e1", "Dentist"), ("e2", "Team call")):
        owner.act("calendar.create", {"id": rid, "date": start, "title": title, "fields": {"starts": start, "ends": end}})
    for level in ("low", "critical"):
        disk["free"] = FREE[level]
        items = owner.attention()
        contracts.validate("AttentionList", {"items": items}, "1.1")
        assert items[0] == {
            "kind": "storage_pressure",
            "record_id": level,
            "title": "",
            "priority": "urgent" if level == "critical" else "normal",
            "key": f"storage_pressure:{level}:{world.clock().date()}",
        }
        assert [i["kind"] for i in items[1:]] == ["calendar_conflict"]  # the owner's own items are still there
        assert {s["area"]: s for s in owner.review()["sections"]}["calendar"]["summary"].startswith("1 event pair")  # the disk is not a calendar item
    disk["free"] = FREE["ok"]
    assert [i["kind"] for i in owner.attention()] == ["calendar_conflict"]
