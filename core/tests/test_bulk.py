"""UC-035, through the signed API 1.1 on the owner-only socket: a bulk change to the owner's own records is previewed (every affected item and the
exact count, nothing written), runs only on exactly the previewed set, reports each item's outcome honestly, and is undone item by item exactly
once, also after a restart. SYNTHETIC records only."""

from __future__ import annotations

import pytest
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.actions import ActionGateway, ActionSpec
from atlas_core.bulk import BulkOperations
from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.recordstore import RecordStore, StoreError

pytestmark = pytest.mark.criterion(6)


def note(i: int, title: str) -> dict:
    return {"id": f"n{i}", "date": f"2026-10-{10 + i:02d}T00:00:00+00:00", "title": title, "fields": {"text": f"synthetic note {i}"}}


@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path)
    core = w.build()
    core.start()
    client = w.client()
    for i, title in enumerate(("Trip draft: Lisbon", "Trip draft: Porto", "Groceries", "Trip draft: Faro"), start=1):
        assert client.act("notes.create", note(i, title))["status"] == "done"
    yield w
    w.close()


def titles(world) -> dict[str, str]:
    return {s.record.record_id: s.record.title for s in world.cores[-1].edits.in_domain("notes")}


def test_a_preview_lists_every_affected_item_with_its_exact_change_and_count_and_writes_nothing(world):
    client, before = world.client(), titles(world)
    seq = world.cores[0].edits.latest_seq()
    preview = client.bulk_preview("notes", "rename", ["n1", "n2", "n3", "n4", "n9"], find="Trip draft: ", replace="Trip: ")
    validate("BulkPreview", preview, "1.1")
    assert preview["count"] == 3 and [i["id"] for i in preview["items"]] == ["n1", "n2", "n4"]
    assert [(i["before"], i["after"], i["version"]) for i in preview["items"]] == [
        ("Trip draft: Lisbon", "Trip: Lisbon", 1),
        ("Trip draft: Porto", "Trip: Porto", 1),
        ("Trip draft: Faro", "Trip: Faro", 1),
    ]
    assert preview["not_affected"] == [{"id": "n3", "code": "no_change"}, {"id": "n9", "code": "not_found"}]
    assert titles(world) == before and world.cores[0].edits.latest_seq() == seq  # a preview writes nothing
    assert world.cores[0].action_gateway.prompts == 0


def test_executing_runs_exactly_the_previewed_set_once_without_a_prompt(world):
    client = world.client()
    preview = client.bulk_preview("notes", "archive", ["n1", "n2", "n4"])
    out = client.bulk_execute(preview)
    validate("BulkResult", out, "1.1")
    assert (out["status"], out["count"], out["done"]) == ("done", 3, 3) and [i["id"] for i in out["items"]] == ["n1", "n2", "n4"]
    assert all(i["status"] == "done" and len(i["action_id"]) == 16 for i in out["items"])
    assert set(titles(world)) == {"n3"} and world.cores[0].action_gateway.prompts == 0
    again = client.bulk_execute(preview)
    assert (again["status"], again["code"]) == ("refused", "preview_used") and set(titles(world)) == {"n3"}  # single-use


@pytest.mark.parametrize("change", ["edited", "archived", "created"])
def test_a_set_that_changed_since_the_preview_is_refused_and_nothing_is_written(world, change):
    client, store = world.client(), world.cores[0].edits
    preview = client.bulk_preview("notes", "set_field", ["n1", "n2", "n5"], field="text", value="tidied")
    assert preview["count"] == 2
    if change == "edited":
        assert client.act("notes.edit", {"id": "n2", "expected_version": 1, "fields": {"text": "changed elsewhere"}})["status"] == "done"
    elif change == "archived":
        assert client.act("notes.archive", {"id": "n2", "expected_version": 1})["status"] == "done"
    else:
        assert client.act("notes.create", note(5, "Arrived later"))["status"] == "done"  # a selected id that was absent now exists: a different set
    seq = store.latest_seq()
    out = client.bulk_execute(preview)
    validate("BulkResult", out, "1.1")
    assert (out["status"], out["code"], out["done"], out["items"]) == ("refused", "preview_stale", 0, [])
    assert store.latest_seq() == seq and store.get("n1").record.fields["text"] == "synthetic note 1"
    assert client.bulk_execute(preview)["code"] == "preview_used"  # the owner previews again


def test_an_execution_that_names_another_set_or_count_is_refused(world):
    client = world.client()
    preview = client.bulk_preview("notes", "archive", ["n1", "n2"])
    forged = client._json("POST", "/v1/actions/bulk/execute", {"preview_id": preview["preview_id"], "set_digest": "0" * 64, "count": 2})
    assert (forged["status"], forged["code"]) == ("refused", "preview_mismatch") and set(titles(world)) == {"n1", "n2", "n3", "n4"}
    other = client.bulk_preview("notes", "archive", ["n1", "n2"])
    wrong_count = client._json("POST", "/v1/actions/bulk/execute", {"preview_id": other["preview_id"], "set_digest": other["set_digest"], "count": 1})
    assert wrong_count["code"] == "preview_mismatch" and set(titles(world)) == {"n1", "n2", "n3", "n4"}
    unknown = client._json("POST", "/v1/actions/bulk/execute", {"preview_id": "f" * 16, "set_digest": other["set_digest"], "count": 2})
    assert unknown["code"] == "unknown_preview"


def test_an_expired_preview_is_refused(world):
    client = world.client()
    preview = client.bulk_preview("notes", "archive", ["n1"])
    world.clock.advance(11 * 60)  # past the ten minutes a preview lasts
    out = client.bulk_execute(preview)
    assert (out["status"], out["code"]) == ("refused", "preview_expired") and "n1" in titles(world)


def test_a_partial_failure_is_reported_item_by_item_and_the_failed_item_is_untouched(world, monkeypatch):
    client, store = world.client(), world.cores[0].edits
    real = store.delete

    def refuse_n2(record_id, expected_version, origin="owner", *, domain=None):
        if record_id == "n2":
            raise StoreError("conflict")  # another writer got there between the check and the write
        return real(record_id, expected_version, origin, domain=domain)

    preview = client.bulk_preview("notes", "archive", ["n1", "n2", "n4"])
    monkeypatch.setattr(store, "delete", refuse_n2)
    out = client.bulk_execute(preview)
    validate("BulkResult", out, "1.1")
    assert (out["status"], out["count"], out["done"]) == ("partial", 3, 2)
    assert [(i["id"], i["status"], i["code"]) for i in out["items"]] == [("n1", "done", ""), ("n2", "refused", "conflict"), ("n4", "done", "")]
    assert out["items"][1]["action_id"] is None and set(titles(world)) == {"n2", "n3"}
    undone = client.bulk_undo(out["bulk_id"])
    assert undone["status"] == "done" and [i["id"] for i in undone["items"]] == ["n4", "n1"]  # only what ran is taken back


def test_none_done_is_failed_not_partial(world, monkeypatch):
    client, store = world.client(), world.cores[0].edits
    preview = client.bulk_preview("notes", "archive", ["n1", "n2"])

    def always(*_a, **_k):
        raise StoreError("conflict")

    monkeypatch.setattr(store, "delete", always)
    out = client.bulk_execute(preview)
    assert (out["status"], out["done"]) == ("failed", 0) and [i["status"] for i in out["items"]] == ["refused", "refused"]


def test_bulk_undo_restores_every_item_exactly_once_even_one_already_undone_on_its_own(world):
    client, store = world.client(), world.cores[0].edits
    before = titles(world)
    out = client.bulk_execute(client.bulk_preview("notes", "rename", ["n1", "n2", "n4"], find="draft", replace="final"))
    assert out["status"] == "done" and titles(world)["n1"] == "Trip final: Lisbon"
    assert client.undo(out["items"][1]["action_id"])["status"] == "done"  # the owner took one back on its own first
    undone = client.bulk_undo(out["bulk_id"])
    validate("BulkUndoResult", undone, "1.1")
    assert undone["status"] == "done"
    assert [(i["id"], i["status"]) for i in undone["items"]] == [("n4", "undone"), ("n2", "already_undone"), ("n1", "undone")]
    assert titles(world) == before
    for rid in ("n1", "n2", "n4"):
        assert [h["op"] for h in store.history(rid)].count("undo_update") == 1  # restored exactly once, never twice
    seq = store.latest_seq()
    again = client.bulk_undo(out["bulk_id"])
    assert (again["status"], again["code"], again["items"]) == ("refused", "already_undone", []) and store.latest_seq() == seq
    assert client.bulk_undo("a" * 16)["code"] == "unknown_bulk"


def test_an_item_changed_after_the_bulk_change_is_not_overwritten_by_its_undo(world):
    client = world.client()
    out = client.bulk_execute(client.bulk_preview("notes", "set_field", ["n1", "n2"], field="text", value="tidied"))
    assert client.act("notes.edit", {"id": "n2", "expected_version": 2, "fields": {"text": "the owner's later words"}})["status"] == "done"
    undone = client.bulk_undo(out["bulk_id"])
    assert undone["status"] == "partial" and [(i["id"], i["status"]) for i in undone["items"]] == [("n2", "failed"), ("n1", "undone")]
    store = world.cores[0].edits
    assert store.get("n2").record.fields["text"] == "the owner's later words" and store.get("n1").record.fields["text"] == "synthetic note 1"
    assert client.bulk_undo(out["bulk_id"])["items"] == [
        {"id": "n2", "status": "failed", "code": "undo_conflict"},
        {"id": "n1", "status": "already_undone", "code": "already_undone"},
    ]


def test_a_bulk_change_is_undone_after_a_restart(world):
    out = world.client().bulk_execute(world.client().bulk_preview("notes", "archive", ["n1", "n4"]))
    assert out["status"] == "done"
    first = world.cores.pop()
    first.close()
    again = world.build()
    again.start()
    undone = world.client().bulk_undo(out["bulk_id"])
    assert undone["status"] == "done" and set(titles(world)) == {"n1", "n2", "n3", "n4"}
    assert world.client().bulk_undo(out["bulk_id"])["code"] == "already_undone"


def test_only_the_owner_can_preview_execute_or_undo_a_bulk_change(world):
    preview = world.client().bulk_preview("notes", "archive", ["n1"])
    device = world.device()
    for call in (
        lambda: device.bulk_preview("notes", "archive", ["n1"]),
        lambda: device.bulk_execute(preview),
        lambda: device.bulk_undo("0" * 16),
    ):
        with pytest.raises(atlas_client.ClientError) as e:
            call()
        assert e.value.code == "forbidden"
    assert "n1" in titles(world)


@pytest.mark.parametrize(
    "body",
    [
        {"domain": "notes", "kind": "erase", "ids": ["n1"]},  # no irreversible kind exists in bulk
        {"domain": "finance", "kind": "archive", "ids": ["n1"]},  # not one of the owner's editable domains
        {"domain": "notes", "kind": "archive", "ids": []},
        {"domain": "notes", "kind": "archive", "ids": ["n1", "n1"]},
        {"domain": "notes", "kind": "archive", "ids": [f"n{i}" for i in range(201)]},
        {"domain": "notes", "kind": "rename", "ids": ["n1"], "find": "", "replace": "x"},
        {"domain": "notes", "kind": "archive", "ids": ["n1"], "extra": "x"},
        {"domain": "notes", "kind": "set_field", "ids": ["n1"], "field": "colour", "value": "x"},  # not a field of the domain
        {"domain": "calendar", "kind": "set_field", "ids": ["c1"], "field": "starts", "value": "2026-10-21T09:00:00+00:00"},  # times move one at a time
    ],
)
def test_a_malformed_or_unsupported_bulk_request_is_refused_and_writes_nothing(world, body):
    with pytest.raises(atlas_client.ClientError) as e:
        world.client()._json("POST", "/v1/actions/bulk/preview", body)
    assert e.value.code == "invalid_request"
    assert set(titles(world)) == {"n1", "n2", "n3", "n4"}


def test_an_action_that_would_prompt_or_cannot_be_undone_is_never_offered_in_bulk(tmp_path):
    from conftest import KEY

    store = RecordStore(tmp_path / "e.db", KEY + "e", frozenset({"notes"}))
    try:
        gateway = ActionGateway()
        gateway.register(ActionSpec("notes.archive", frozenset({"local_irreversible"}), lambda p: {}))
        bulk = BulkOperations(gateway, store)
        with pytest.raises(CoreError) as e:
            bulk.preview({"domain": "notes", "kind": "archive", "ids": ["n1"]})
        assert e.value.code == "not_found" and gateway.prompts == 0
    finally:
        store.close()


def test_a_rename_with_an_empty_find_is_refused_by_the_core_not_only_by_the_api(tmp_path):
    store = RecordStore(tmp_path / "e.db", "synthetic-key-bulk-core-check", frozenset({"notes"}))
    try:
        gateway = ActionGateway()
        gateway.register(ActionSpec("notes.edit", frozenset({"local_reversible"}), lambda p: {}, undo=lambda p: {}))
        bulk = BulkOperations(gateway, store)
        for find in ("", "x" * 201):
            with pytest.raises(CoreError) as e:
                bulk.preview({"domain": "notes", "kind": "rename", "ids": ["n1"], "find": find, "replace": "x"})
            assert e.value.code == "invalid_request"
    finally:
        store.close()


def _signed_bulk_fixture(tmp_path):
    from test_first_use_workflow import _api

    world = OpsWorld(tmp_path)
    core = world.build()
    call = _api(world, core)
    for i, title in enumerate(("Trip draft: Lisbon", "Trip draft: Porto", "Trip draft: Faro"), start=1):
        command = {"action": "notes.create", "payload": note(i, title), "idempotency_key": f"create-synthetic-bulk-note-{i}"}
        assert call("POST", "/v1/actions", command)["status"] == "done"
    preview = call(
        "POST", "/v1/actions/bulk/preview", {"domain": "notes", "kind": "rename", "ids": ["n1", "n2", "n3"], "find": "Trip draft:", "replace": "Trip:"}
    )
    request = {key: preview[key] for key in ("preview_id", "set_digest", "count")}
    return world, core, call, request


def test_a_bulk_change_stops_after_the_current_item_if_the_preview_expires(tmp_path, monkeypatch):
    world, core, call, request = _signed_bulk_fixture(tmp_path)
    try:
        propose = core.action_gateway.propose

        def expire_after_first(action, payload, **kw):
            result = propose(action, payload, **kw)
            if payload["id"] == "n1":
                world.clock.advance(601)
            return result

        monkeypatch.setattr(core.action_gateway, "propose", expire_after_first)
        outcome = call("POST", "/v1/actions/bulk/execute", request)
        assert outcome["status"] == "partial" and outcome["count"] == 3 and outcome["done"] == 1
        assert [(row["id"], row["status"]) for row in outcome["items"]] == [("n1", "done"), ("n2", "refused"), ("n3", "refused")]
        assert titles(world) == {"n1": "Trip: Lisbon", "n2": "Trip draft: Porto", "n3": "Trip draft: Faro"}
        assert call("POST", "/v1/actions/bulk/execute", request)["code"] == "preview_used"
    finally:
        world.close()


def test_a_bulk_preview_cannot_be_used_by_a_different_owner_identity(tmp_path):
    from test_first_use_workflow import CLIENT

    world, core, _, request = _signed_bulk_fixture(tmp_path)
    try:
        ops = core.operations
        args = (request["preview_id"], request["set_digest"], request["count"])
        assert ops.bulk_execute(*args, owner="other-signed-owner")["code"] == "unknown_preview"
        assert set(titles(world).values()) == {"Trip draft: Lisbon", "Trip draft: Porto", "Trip draft: Faro"}
        assert ops.bulk_execute(*args, owner=CLIENT)["done"] == 3
    finally:
        world.close()


def test_bulk_undo_stops_on_shutdown_and_remaining_items_can_be_undone_after_a_restart(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    world, core, call, request = _signed_bulk_fixture(tmp_path)
    try:
        done = call("POST", "/v1/actions/bulk/execute", request)
        assert done["done"] == 3
        undo = core.action_gateway.undo

        def pause_after_first(action_id, **kwargs):
            result = undo(action_id, **kwargs)
            core.api.begin_shutdown()
            return result

        monkeypatch.setattr(core.action_gateway, "undo", pause_after_first)
        command = {"bulk_id": done["bulk_id"]}
        assert call("POST", "/v1/actions/bulk/undo", command, status=403)["code"] == "forbidden"
        assert titles(world) == {"n1": "Trip: Lisbon", "n2": "Trip: Porto", "n3": "Trip draft: Faro"}
        assert core.close()
        core = world.build()
        result = _api(world, core)("POST", "/v1/actions/bulk/undo", command)
        assert result["status"] == "done" and result["items"][0]["status"] == "already_undone"
        assert set(titles(world).values()) == {"Trip draft: Lisbon", "Trip draft: Porto", "Trip draft: Faro"}
    finally:
        world.close()


def test_a_lost_bulk_reply_can_be_recovered_read_only_after_restart_without_rerunning_items(tmp_path):
    from test_first_use_workflow import _api

    world, core, call, request = _signed_bulk_fixture(tmp_path)
    try:
        id_body = {"bulk_id": request["preview_id"]}
        status_route = "/v1/actions/bulk/status"
        assert call("POST", status_route, id_body) == {"status": "unknown", **id_body, "confirmed_ids": [], "undo_available": False}
        applied = call("POST", "/v1/actions/bulk/execute", request)
        assert applied["bulk_id"] == request["preview_id"] and applied["done"] == 3
        assert core.close()
        core = world.build()
        call = _api(world, core)
        seq = core.edits.latest_seq()
        receipt = call("POST", status_route, id_body)
        validate("BulkStatusResult", receipt, "1.1")
        assert receipt == {"status": "recorded", **id_body, "confirmed_ids": ["n1", "n2", "n3"], "undo_available": True}
        assert core.edits.latest_seq() == seq
        assert titles(world) == {"n1": "Trip: Lisbon", "n2": "Trip: Porto", "n3": "Trip: Faro"}
        assert call("POST", "/v1/actions/bulk/undo", id_body)["status"] == "done"
        assert not call("POST", status_route, id_body)["undo_available"]
    finally:
        world.close()
