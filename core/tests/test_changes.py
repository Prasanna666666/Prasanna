"""UC-005 "What changed?": a durable "last looked" baseline in the Core, a deterministic summary of what was added, edited or removed since then
across the owner's own records and the indexed sources (ids, kinds, times and counts; record titles only), and the signed, owner-only API 1.1
route that reads it and moves the baseline. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import KEY
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core import changes
from atlas_core.changes import ChangeLog
from atlas_core.contracts import ContractError, validate
from atlas_core.errors import CoreError
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class FakeIndex:
    def __init__(self, items: dict[str, tuple[str, str | None]]) -> None:
        self.items, self.permitted = items, True

    def fingerprints(self):
        return dict(self.items) if self.permitted else None


def note(rid: str, title: str, text: str = "x") -> Record:
    return Record(rid, "notes", "2026-10-18T00:00:00+00:00", title, {"text": text})


@pytest.fixture
def setup(tmp_path):
    clock = Clock()
    store = RecordStore(tmp_path / "edits.db", KEY, frozenset({"notes", "calendar"}), clock)
    docs = FakeIndex({"doc-a": ("a" * 64, "2026-10-01T00:00:00+00:00"), "doc-b": ("b" * 64, None)})
    mail = FakeIndex({"msg-1": ("c" * 64, None)})
    yield store, docs, mail, ChangeLog(store, {"documents": docs, "mail": mail, "finance": FakeIndex({"fin-1": ("d" * 64, None)})}, clock), tmp_path, clock
    store.close()


def seen(log: ChangeLog) -> dict:
    now = log.summary()
    return log.seen(now["through_seq"], now["sources_digest"])


def test_before_the_owner_first_looks_nothing_is_compared_and_marking_seen_starts_the_baseline(setup):
    store, _docs, _mail, log, *_ = setup
    store.create(note("n1", "Passport"))
    first = log.summary()
    validate("ChangeSummary", first, "1.1")
    assert first["state"] == "no_baseline" and first["records"] == [] and first["sources"] == [] and "since" not in first
    after = seen(log)
    validate("ChangeSummary", after, "1.1")
    assert after["state"] == "no_changes" and after["counts"] == {"added": 0, "edited": 0, "removed": 0} and "since" in after


def test_added_edited_and_removed_records_and_sources_are_listed_with_ids_and_times_and_counted(setup):
    store, docs, mail, log, *_ = setup
    store.create(note("n1", "Passport"))
    store.create(note("n2", "Boiler"))
    store.create(note("n3", "Old list"))
    seen(log)
    store.update("n1", 1, fields={"text": "Renew it"})
    store.delete("n3", 1)
    store.create(note("n4", "Garden"))
    store.create(note("n5", "Scratch"))
    store.delete("n5", 1)  # created and removed again since: nothing to report
    store.update("n2", 1, title="Boiler!")
    store.update("n2", 2, title="Boiler")  # changed and changed back: nothing differs
    docs.items["doc-a"] = ("e" * 64, "2026-11-01T08:00:00+00:00")
    del docs.items["doc-b"]
    mail.items["msg-2"] = ("f" * 64, "2026-11-01T07:00:00+00:00")
    out = log.summary()
    validate("ChangeSummary", out, "1.1")
    assert out["state"] == "changes" and out["counts"] == {"added": 2, "edited": 2, "removed": 2}
    assert sorted((r["id"], r["change"], r["title"]) for r in out["records"]) == [
        ("n1", "edited", "Passport"),
        ("n3", "removed", "Old list"),
        ("n4", "added", "Garden"),
    ]
    assert all(r["at"].startswith("2026-11-01T09:") and r["domain"] == "notes" for r in out["records"])
    assert out["sources"] == [
        {"source_id": "doc-a", "source_type": "documents", "change": "edited", "dated": "2026-11-01T08:00:00+00:00"},
        {"source_id": "doc-b", "source_type": "documents", "change": "removed"},
        {"source_id": "msg-2", "source_type": "mail", "change": "added", "dated": "2026-11-01T07:00:00+00:00"},
    ]
    assert out["not_checked"] == ["finance"]  # a restricted domain is never compared here
    assert seen(log)["state"] == "no_changes"  # the baseline moved to what was shown


def test_the_baseline_is_durable_across_a_restart(tmp_path):
    clock, docs = Clock(), FakeIndex({"doc-a": ("a" * 64, None)})
    store = RecordStore(tmp_path / "edits.db", KEY, frozenset({"notes"}), clock)
    store.create(note("n1", "Passport"))
    seen(ChangeLog(store, {"documents": docs}, clock))
    store.close()
    reopened = RecordStore(tmp_path / "edits.db", KEY, frozenset({"notes"}), clock)
    try:
        reopened.create(note("n2", "Boiler"))
        out = ChangeLog(reopened, {"documents": docs}, clock).summary()
        assert out["state"] == "changes" and [(r["id"], r["change"]) for r in out["records"]] == [("n2", "added")] and out["sources"] == []
    finally:
        reopened.close()


def test_a_source_that_is_not_permitted_now_is_not_checked_and_never_reads_as_removed(setup):
    _store, docs, _mail, log, *_ = setup
    seen(log)
    docs.permitted = False
    out = log.summary()
    assert out["state"] == "no_changes" and "documents" in out["not_checked"]
    seen(log)
    docs.permitted = True
    assert log.summary()["state"] == "no_changes"  # its old baseline was kept while it was not checked


def test_marking_seen_a_summary_that_is_no_longer_current_is_refused_and_the_baseline_stays(setup):
    store, docs, _mail, log, *_ = setup
    seen(log)
    shown = log.summary()
    store.create(note("n9", "Arrived after it was shown"))
    with pytest.raises(CoreError) as error:
        log.seen(shown["through_seq"], shown["sources_digest"])
    assert error.value.code == "conflict"
    docs.items["doc-z"] = ("9" * 64, None)
    now = log.summary()
    assert {r["id"] for r in now["records"]} == {"n9"} and [s["source_id"] for s in now["sources"]] == ["doc-z"]
    with pytest.raises(CoreError):
        log.seen(now["through_seq"], shown["sources_digest"])


def test_the_contract_is_strict_about_the_summary_and_the_seen_request(setup):
    _store, _docs, _mail, log, *_ = setup
    validate("ChangeSeenRequest", {"through_seq": 0, "sources_digest": "0" * 64}, "1.1")
    for bad in ({"through_seq": 0}, {"through_seq": -1, "sources_digest": "0" * 64}, {"through_seq": 0, "sources_digest": "0" * 64, "note": "x"}):
        with pytest.raises(ContractError):
            validate("ChangeSeenRequest", bad, "1.1")
    first = log.summary()
    for bad in (
        {**first, "since": first["as_of"]},  # no baseline yet, so no "since"
        {**first, "state": "changes"},  # changes with nothing listed
        {**first, "excerpt": "free text"},
        {**first, "sources": [{"source_id": "doc-a", "source_type": "documents", "change": "added", "text": "content"}]},
    ):
        with pytest.raises(ContractError):
            validate("ChangeSummary", bad, "1.1")


@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path)
    core = w.build()
    core.start()
    yield w
    w.close()


def test_the_signed_api_1_1_route_reads_what_changed_and_moves_the_baseline_for_the_owner_only(world):
    owner = world.client()
    first = owner._json("GET", "/v1/changes")
    validate("ChangeSummary", first, "1.1")
    assert first["state"] == "no_baseline"
    marked = owner._json("POST", "/v1/changes/seen", {"through_seq": first["through_seq"], "sources_digest": first["sources_digest"]})
    validate("ChangeSummary", marked, "1.1")
    assert marked["state"] == "no_changes"
    owner.act("notes.create", {"id": "n1", "date": "2026-10-18T00:00:00+00:00", "title": "Passport", "fields": {"text": "Renew it."}})
    now = owner._json("GET", "/v1/changes")
    validate("ChangeSummary", now, "1.1")
    assert [(r["id"], r["change"], r["title"]) for r in now["records"]] == [("n1", "added", "Passport")] and now["counts"]["added"] >= 1
    with pytest.raises(atlas_client.ClientError) as stale:
        owner._json("POST", "/v1/changes/seen", {"through_seq": first["through_seq"], "sources_digest": first["sources_digest"]})
    assert stale.value.code == "conflict"
    for call in (lambda d: d._json("GET", "/v1/changes"), lambda d: d._json("POST", "/v1/changes/seen", {"through_seq": 0, "sources_digest": "0" * 64})):
        with pytest.raises(atlas_client.ClientError) as refused:
            call(world.device())
        assert refused.value.code == "forbidden"


def test_a_truncated_change_summary_requires_the_final_page_of_the_same_snapshot(world, monkeypatch):
    monkeypatch.setattr(changes, "MAX_ITEMS", 1)
    owner = world.client()
    route = "/v1/changes/page"
    first = owner._json("POST", route, {"cursor": None})
    initial = first["summary"]
    owner._json("POST", "/v1/changes/seen", {"through_seq": initial["through_seq"], "sources_digest": initial["sources_digest"]})

    def add(identifier):
        owner.act("notes.create", {"id": identifier, "date": "2026-10-18T00:00:00+00:00", "title": identifier, "fields": {"text": "Synthetic note"}})

    add("note-a")
    add("note-b")
    first = owner._json("POST", route, {"cursor": None})
    assert first["summary"]["truncated"] and first["seen_receipt"] is None
    summary = first["summary"]
    request = {"through_seq": summary["through_seq"], "sources_digest": summary["sources_digest"]}
    with pytest.raises(atlas_client.ClientError) as blocked:
        owner._json("POST", "/v1/changes/seen", request)
    assert blocked.value.code == "conflict"
    with pytest.raises(atlas_client.ClientError) as unauthorized:
        world.device()._json("POST", route, {"cursor": first["next_page"]})
    assert unauthorized.value.code == "forbidden"

    second = owner._json("POST", route, {"cursor": first["next_page"]})
    assert second["next_page"] is None and not second["summary"]["truncated"]
    assert {row["id"] for page in (first, second) for row in page["summary"]["records"]} == {"note-a", "note-b"}
    add("note-c")
    with pytest.raises(atlas_client.ClientError) as stale_page:
        owner._json("POST", route, {"cursor": first["next_page"]})
    assert stale_page.value.code == "conflict"
    request["seen_receipt"] = second["seen_receipt"]
    with pytest.raises(atlas_client.ClientError) as stale_receipt:
        owner._json("POST", "/v1/changes/seen", request)
    assert stale_receipt.value.code == "conflict"

    page = owner._json("POST", route, {"cursor": None})
    seen_ids = []
    while True:
        seen_ids.extend(row["id"] for row in page["summary"]["records"])
        if page["next_page"] is None:
            break
        page = owner._json("POST", route, {"cursor": page["next_page"]})
    assert len(seen_ids) == 3 and set(seen_ids) == {"note-a", "note-b", "note-c"}
    summary = page["summary"]
    request = {"through_seq": summary["through_seq"], "sources_digest": summary["sources_digest"], "seen_receipt": page["seen_receipt"]}
    assert owner._json("POST", "/v1/changes/seen", request)["state"] == "no_changes"


def test_every_added_source_is_returned_across_the_real_page_limit(setup):
    _, docs, _, log, *_ = setup
    seen(log)
    additions = {f"doc-{i:03}": ("a" * 64, None) for i in range(changes.MAX_ITEMS + 1)}
    docs.items.update(additions)
    first = log.page(None)
    assert len(first["summary"]["sources"]) == changes.MAX_ITEMS
    last = log.page(first["next_page"])
    assert len(last["summary"]["sources"]) == 1
    assert last["seen_receipt"] and last["next_page"] is None
    assert {row["source_id"] for page in (first, last) for row in page["summary"]["sources"]} == set(additions)


def test_equal_ids_from_two_sources_are_compared_independently(setup):
    _store, docs, mail, log, *_ = setup
    docs.items["same"] = ("a" * 64, None)
    mail.items["same"] = ("b" * 64, None)
    seen(log)
    docs.items["same"] = ("c" * 64, None)
    del mail.items["same"]
    assert log.summary()["sources"] == [
        {"source_id": "same", "source_type": "documents", "change": "edited"},
        {"source_id": "same", "source_type": "mail", "change": "removed"},
    ]


def test_incomplete_or_withdrawn_scan_never_reports_false_removals(setup):
    store, docs, mail, _, _, clock = setup

    class Access:
        def __init__(self):
            self.visible = {"documents", "mail"}

        def grant_id(self, name):
            return name + "-grant" if name in self.visible else None

        def retain_granted(self, observed):
            return set(observed) & self.visible

    access = Access()
    docs.coverage = lambda: {"complete": True}
    log = ChangeLog(store, {"documents": docs, "mail": mail}, clock, access)
    seen(log)
    del docs.items["doc-a"]
    docs.coverage = lambda: {"complete": False}
    incomplete = log.summary()
    assert incomplete["not_checked"] == ["documents"] and incomplete["sources"] == []
    seen(log)
    docs.coverage = lambda: {"complete": True}

    def last_fingerprints():
        access.visible.remove("documents")
        return dict(docs.items)

    original = docs.fingerprints
    docs.fingerprints = last_fingerprints
    revoked = log.summary()
    assert revoked["not_checked"] == ["documents"] and revoked["sources"] == []
    access.visible.add("documents")
    docs.fingerprints = original
    assert log.summary()["sources"] == [{"source_id": "doc-a", "source_type": "documents", "change": "removed"}]


def test_portable_signed_changes_review_uses_the_shown_final_receipt(tmp_path):
    import json

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        page_path, seen_path = "/v1/changes/page", "/v1/changes/seen"

        def post(path, body, owner=True):
            client, key = ("client-mac-0001", world.key) if owner else ("phone-device-0001", world.device_key)
            raw = json.dumps(body).encode()
            headers = sign_request(key, client, "POST", path, raw, world.clock(), version="1.1")
            response = core.api.handle(Request("POST", path, headers, raw))
            return response.status, json.loads(response.body)

        status, first = post(page_path, {"cursor": None})
        assert status == 200 and first["summary"]["state"] == "no_baseline"

        def receipt(page):
            return {key: page["summary"][key] for key in ("through_seq", "sources_digest")} | {"seen_receipt": page["seen_receipt"]}

        assert post(seen_path, receipt(first))[0] == 200
        core.edits.create(note("portable-note", "Synthetic changed note"))
        status, current = post(page_path, {"cursor": None})
        assert status == 200 and current["summary"]["records"][0]["id"] == "portable-note"
        assert post(seen_path, receipt(current), owner=False)[0] == 403
        assert post(seen_path, receipt(current))[1]["state"] == "no_changes"
    finally:
        world.close()


def test_seen_cannot_commit_if_new_record_arrives_after_exact_review(setup, monkeypatch):
    store, _, _, log, *_ = setup
    original = store.set_baseline

    def append_before_baseline(owner, seq, sources, *, before_commit):
        store.create(note("late-row", "Changed after review"))
        return original(owner, seq, sources, before_commit=before_commit)

    monkeypatch.setattr(store, "set_baseline", append_before_baseline)
    snapshot = log.page(None)
    state = snapshot["summary"]
    with pytest.raises(CoreError, match="conflict"):
        log.seen(state["through_seq"], state["sources_digest"], snapshot["seen_receipt"])
    assert store.baseline(changes.OWNER) is None


@pytest.mark.parametrize("lease", ["owner", "source"])
def test_signed_seen_rolls_back_a_staged_receipt_after_late_authority_loss(tmp_path, monkeypatch, lease):
    from test_first_use_workflow import _api

    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        world.enable(core, "documents")
        call = _api(world, core)
        page = call("POST", "/v1/changes/page", {"cursor": None})
        summary = page["summary"]
        receipt = {"through_seq": summary["through_seq"], "sources_digest": summary["sources_digest"], "seen_receipt": page["seen_receipt"]}
        assert core.edits is not None
        original = core.edits.set_baseline

        def remove_authority(owner, seq, sources, *, before_commit):
            def after_stage():
                if lease == "source":
                    core.designation.withdraw("documents", "withdraw-at-review-commit")
                else:
                    world.clients.revoke("client-mac-0001")
                before_commit()

            return original(owner, seq, sources, before_commit=after_stage)

        monkeypatch.setattr(core.edits, "set_baseline", remove_authority)
        expected = 409 if lease == "source" else 403
        assert "through_seq" not in call("POST", "/v1/changes/seen", receipt, status=expected)
        assert core.edits.baseline(changes.OWNER) is None
    finally:
        world.close()


def test_signed_change_page_does_not_deliver_a_review_receipt_after_source_replacement(tmp_path, monkeypatch):
    from test_first_use_workflow import _api

    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        world.enable(core, "documents")
        call = _api(world, core)
        encode = core.api._reply

        def replace_before_reply(status, value, contract, version="1.0"):
            reply = encode(status, value, contract, version)
            if contract == "ChangePage":
                core.designation.withdraw("documents", "withdraw-before-change-page")
                world.enable(core, "documents")
            return reply

        monkeypatch.setattr(core.api, "_reply", replace_before_reply)
        result = call("POST", "/v1/changes/page", {"cursor": None}, status=409)
        assert "seen_receipt" not in result and "summary" not in result
    finally:
        world.close()
