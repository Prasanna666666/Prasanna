"""UC-035: a bulk preview shows every changed value exactly as it is stored (no whitespace collapse, no truncation; a value the contract cannot
carry is left out and named, never shortened), and a bulk run whose receipt is not written after some items ran stays recoverable: its status and
undo cover every completed item. SYNTHETIC records only."""

from __future__ import annotations

import pytest
from test_bulk import _signed_bulk_fixture
from test_first_use_workflow import CLIENT
from test_operations_api import OpsWorld

from atlas_core.recordstore import StoreError

pytestmark = pytest.mark.criterion(6)


def note(i: int, title: str, text: str) -> dict:
    return {"id": f"n{i}", "date": f"2026-10-{10 + i:02d}T00:00:00+00:00", "title": title, "fields": {"text": text}}


@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path)
    core = w.build()
    core.start()
    client = w.client()
    assert client.act("notes.create", note(1, "alpha  beta", "long  text " * 40))["status"] == "done"  # 440 characters, double spaces kept
    assert client.act("notes.create", note(2, "title two", "y" * 600))["status"] == "done"  # content longer than the contract can show
    assert client.act("notes.create", note(3, "old title", "short"))["status"] == "done"
    yield w
    w.close()


def stored(world, rid: str):
    return world.cores[-1].edits.get(rid).record


def test_a_preview_shows_repeated_spaces_and_long_content_exactly_as_stored(world):
    client = world.client()
    # a rename whose new title has a double space: the preview must show exactly what will be stored
    preview = client.bulk_preview("notes", "rename", ["n3"], find="old title", replace="alpha  beta")
    assert preview["items"][0]["after"] == "alpha  beta"
    out = client.bulk_execute(preview)
    assert out["status"] == "done" and stored(world, "n3").title == preview["items"][0]["after"]
    # long existing content (under the contract's 500 characters) is shown in full, equal to what is stored
    preview = client.bulk_preview("notes", "set_field", ["n1"], field="text", value="new  value")
    item = preview["items"][0]
    assert item["title"] == "alpha  beta" and item["before"] == stored(world, "n1").fields["text"] and len(item["before"]) == 440
    assert client.bulk_execute(preview)["status"] == "done"
    assert stored(world, "n1").fields["text"] == item["after"] == "new  value"


def test_a_value_the_preview_cannot_show_exactly_is_named_as_not_affected_never_shortened(world):
    client = world.client()
    preview = client.bulk_preview("notes", "set_field", ["n2", "n3"], field="text", value="new")
    assert [i["id"] for i in preview["items"]] == ["n3"]  # n2's text is over 500 characters: not shown, so not changed
    assert preview["not_affected"] == [{"id": "n2", "code": "invalid"}]
    assert all(i["before"] is None or len(i["before"]) <= 500 for i in preview["items"])
    assert stored(world, "n2").fields["text"] == "y" * 600


def test_a_receipt_write_failure_before_any_effect_runs_nothing(world, monkeypatch):
    client, store = world.client(), world.cores[0].edits
    preview = client.bulk_preview("notes", "archive", ["n1", "n3"])
    seq = store.latest_seq()

    def refuse(*_a, **_k):
        raise StoreError("disk full")

    monkeypatch.setattr(store, "put_bulk", refuse)
    out = client.bulk_execute(preview)
    assert (out["status"], out["code"], out["done"]) == ("refused", "journal_unavailable", 0)
    assert store.latest_seq() == seq and {"n1", "n3"} <= set(stored_ids(world))


def stored_ids(world):
    return [s.record.record_id for s in world.cores[-1].edits.in_domain("notes")]


def test_a_receipt_failure_after_one_item_leaves_status_recoverable_and_undo_covers_the_completed_item(tmp_path, monkeypatch):
    from test_bulk import titles

    world, core, _call, request = _signed_bulk_fixture(tmp_path)
    try:
        propose = core.action_gateway.propose

        def crash_on_second(action, payload, **kw):
            if payload["id"] == "n2":
                raise RuntimeError("process stopped before the receipt was written")
            return propose(action, payload, **kw)

        monkeypatch.setattr(core.action_gateway, "propose", crash_on_second)
        with pytest.raises(RuntimeError):
            core.operations.bulk_execute(request["preview_id"], request["set_digest"], request["count"], owner=CLIENT)
        assert titles(world) == {"n1": "Trip: Lisbon", "n2": "Trip draft: Porto", "n3": "Trip draft: Faro"}
        receipt = core.operations.bulk_status(request["preview_id"])
        assert (receipt["status"], receipt["confirmed_ids"], receipt["undo_available"]) == ("recorded", ["n1"], True)
        undone = core.operations.bulk_undo(request["preview_id"])
        assert (undone["status"], [(i["id"], i["status"]) for i in undone["items"]]) == ("done", [("n1", "undone")])
        assert titles(world) == {"n1": "Trip draft: Lisbon", "n2": "Trip draft: Porto", "n3": "Trip draft: Faro"}
    finally:
        world.close()
