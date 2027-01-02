"""WP3.4b: API 1.1 is served additively. The applied version is signed (no downgrade or upgrade by header), the echo header is present, the answer carries coverage and the
model identity, and 1.0 behaves exactly as before."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import KEY, T0, StubModel, World, grant, request
from test_api import Harness

from atlas_core import contracts
from atlas_core.actions import ActionGateway, ActionNotPerformed, ActionSpec
from atlas_core.briefing import BriefingService, BriefingSources
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.coverage import build_coverage, required_limitations
from atlas_core.errors import CoreError
from atlas_core.gate import ModelAnswer
from atlas_core.memory import MemoryStore
from atlas_core.operations import Operations

H = "x-atlas-api-version"


class IdentModel(StubModel):
    def generate(self, context):
        return dataclasses.replace(super().generate(context), identity=("primary-1", "primary", "stub"))


def govern_erasure(h: Harness) -> None:
    """Route memory.erase through an in-memory Action Gateway, as the app does (PRD 4.4 category 3), so a deletion needs an approval."""
    gateway, refusal = ActionGateway(), {}

    def erase(payload):
        gate = gateway.current_dispatch_authorized
        try:
            if payload.get("review") is None:
                return h.api._memory.delete(payload["memory_ids"], owner_active=gate)
            return h.api._memory.delete_reviewed_source(payload["memory_ids"], payload["review"], owner_active=gate)
        except CoreError as error:
            if error.code == "timeout":
                raise
            refusal["code"] = error.code
            raise ActionNotPerformed(error.code) from None

    gateway.register(ActionSpec("memory.erase", frozenset({"local_irreversible"}), erase))
    h.api._ops = Operations(gateway, None)
    h.api._memory_erase_fault = lambda: refusal.pop("code", None)


def approved_delete(h: Harness, body: dict) -> tuple[int, dict]:
    """The owner's approval flow for a deletion: the held answer, the approval, then the approved deletion."""
    status, held = h.json("POST", "/v1/memory/delete", body, version="1.1")
    assert status == 200 and held["status"] == "needs_approval" and held["code"] == "category_3"
    h.json("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]}, version="1.1")
    return h.json("POST", "/v1/memory/delete", {**body, "approval_id": held["approval_id"]}, version="1.1")


def report(**over):
    base = {"total": 4, "searched": 4, "pending": 0, "unsupported": 0, "failed": 0, "failed_reasons": {}, "scan_complete": True, "paused": None}
    return {**base, **over}


@pytest.fixture
def h(tmp_path) -> Harness:
    h = Harness(World(tmp_path, [grant("documents")], IdentModel()))
    h.w.service._d.coverage = {"documents": report}
    return h


def done(h: Harness) -> str:
    _, rec = h.json("POST", "/v1/tasks", request(), version="1.1", headers={H: "1.1"})
    h.w.service.run(rec["task_id"])
    return rec["task_id"]


def test_a_1_1_answer_carries_coverage_model_and_the_echo_header(h):
    tid = done(h)
    r = h.call("GET", f"/v1/tasks/{tid}/answer", version="1.1")
    body = json.loads(r.body)
    assert r.status == 200 and r.headers[H] == "1.1"
    assert body["coverage"]["state"] == "complete" and body["coverage"]["searched"] == 4 and body["coverage"]["pending"] == []
    assert body["model"] == {"model_id": "primary-1", "role": "primary", "runtime": "stub"}  # old/fake gateways may not carry a routing receipt
    contracts.validate("AnswerEnvelope", body, "1.1")


def test_1_0_is_unchanged_no_coverage_no_model_no_echo(h):
    _, rec = h.json("POST", "/v1/tasks", request())
    h.w.service.run(rec["task_id"])
    r = h.call("GET", f"/v1/tasks/{rec['task_id']}/answer")
    body = json.loads(r.body)
    assert H not in r.headers and "coverage" not in body and "model" not in body
    contracts.validate("AnswerEnvelope", body, "1.0")


def test_the_applied_version_is_signed_so_the_header_cannot_be_added_or_stripped(h):
    assert h.call("GET", "/v1/tasks/aaaaaaaa", version="1.0", headers={H: "1.1"}).status == 401  # signed for 1.0, relabelled 1.1
    from conftest import signed

    from atlas_core.api import Request

    head = signed(h.key, "GET", "/v1/tasks/aaaaaaaa", b"", h.w.clock(), version="1.1")
    head.pop(H)
    assert h.api.handle(Request("GET", "/v1/tasks/aaaaaaaa", head, b"")).status == 401


def test_the_discovery_call_is_never_negotiated_and_has_no_echo(h):
    r = h.call("GET", "/v1/version", headers={H: "1.1"})
    assert r.status == 200 and H not in r.headers


def test_an_unknown_version_is_refused_after_authentication(h):
    assert h.call("POST", "/v1/tasks", request(), headers={H: "1.2"}).status == 426
    assert h.call("POST", "/v1/tasks", request(), headers={H: "1.2"}, sign=False).status == 401


def test_coverage_states_are_honest_and_tie_to_limitations(h):
    now = h.w.clock()
    cases = {
        "indexing": (report(pending=2, searched=2), ["indexing_incomplete"]),
        "partial": (report(failed=1, failed_reasons={"corrupt": 1}, searched=3), ["partial_work"]),
        "complete": (report(), []),
    }
    for state, (rep, limits) in cases.items():
        h.w.service._d.coverage = {"documents": lambda rep=rep: rep}
        c = build_coverage(["documents"], h.w.service._d.coverage, now)
        assert c["state"] == state and required_limitations(c) == limits
        tid = done(h) if state == "complete" else None
        if tid is None:
            _, rec = h.json("POST", "/v1/tasks", request(key=f"idem-key-{state}"), version="1.1", headers={H: "1.1"})
            h.w.service.run(rec["task_id"])
            tid = rec["task_id"]
        body = json.loads(h.call("GET", f"/v1/tasks/{tid}/answer", version="1.1").body)
        assert body["coverage"]["state"] == state and all(x in body["limitations"] for x in limits)


def test_failed_reasons_unsupported_and_unknown_sources_map_without_guessing():
    now = T0
    c = build_coverage(
        ["documents", "mail"],
        {"documents": lambda: report(failed=3, failed_reasons={"oversized": 1, "unreadable": 1}, unsupported=2), "mail": lambda: report(total=1, searched=1)},
        now,
    )
    assert c["state"] == "partial" and c["total"] == 5
    assert {f["reason_code"]: f["count"] for f in c["failed"]} == {"too_large": 1, "extraction_failed": 2}
    assert c["pending"] == [{"category": "unsupported_source", "count": 2}] and required_limitations(c) == ["source_unsupported", "partial_work"]
    unknown = build_coverage(["finance"], {}, now)
    assert unknown["state"] == "partial" and unknown["total"] is None
    for value in (c, unknown):
        contracts.validate("Coverage", value, "1.1")


def test_a_withheld_1_1_answer_reports_no_coverage_of_the_revoked_source_and_no_model(h):
    tid = done(h)
    h.w.grants._grants[:] = []
    body = json.loads(h.call("GET", f"/v1/tasks/{tid}/answer", version="1.1").body)
    assert body["coverage"]["searched"] == 0 and body["coverage"]["total"] == 0 and "model" not in body
    contracts.validate("AnswerEnvelope", body, "1.1")


def test_the_1_1_event_stream_carries_the_upgraded_final_answer_and_1_0_does_not(h):
    tid = done(h)
    r = h.call("GET", f"/v1/tasks/{tid}/events?after=0", version="1.1")
    events = [json.loads(x[6:]) for x in b"".join(r.stream).decode().splitlines() if x.startswith("data: ")]
    final = next(e for e in events if e["type"] == "final")
    assert final["answer"]["coverage"]["state"] == "complete" and H in r.headers
    r0 = h.call("GET", f"/v1/tasks/{tid}/events?after=0")
    final0 = next(json.loads(x[6:]) for x in b"".join(r0.stream).decode().splitlines() if x.startswith("data: ") and '"final"' in x)
    assert "coverage" not in final0["answer"]


def test_a_task_without_a_model_identity_has_no_model_field(tmp_path):
    h = Harness(World(tmp_path, [grant("documents")]))
    tid = done(h)
    body = json.loads(h.call("GET", f"/v1/tasks/{tid}/answer", version="1.1").body)
    assert "model" not in body and body["coverage"]["state"] == "partial"  # no coverage provider: unknown, never "complete"


def test_a_gateway_less_answer_has_no_identity():
    assert ModelAnswer("x").identity is None


def test_complete_coverage_has_searched_equal_to_total():
    rng = __import__("random").Random(3)
    for _ in range(300):
        indexed, pending, unsupported, failed = (rng.choice([0, 0, 1, 5]) for _ in range(4))
        rep = report(
            total=indexed + pending + unsupported + failed,
            searched=indexed,
            pending=pending,
            unsupported=unsupported,
            failed=failed,
            scan_complete=rng.random() < 0.8,
        )
        c = build_coverage(["documents"], {"documents": lambda rep=rep: rep}, T0)
        contracts.validate("Coverage", c, "1.1")
        if c["state"] == "complete":
            assert c["searched"] == c["total"] and c["pending"] == [] and c["failed"] == []


def test_the_compute_route_is_1_1_only_exact_validated_and_leaks_nothing(h, caplog):
    def post(body, version="1.1"):
        return h.call("POST", "/v1/compute", body, version=version, headers={H: version} if version == "1.1" else None)

    ok = post({"kind": "arithmetic", "args": ["0.1 + 0.2"]})
    assert ok.status == 200 and json.loads(ok.body)["value"] == "0.3" and ok.headers[H] == "1.1"
    assert post({"kind": "arithmetic", "args": ["0.1 + 0.2"]}, version="1.0").status == 404
    for bad in (
        {"kind": "arithmetic", "args": ["1 / 0"]},
        {"kind": "weekday", "args": ["2026-02-30"]},
        {"kind": "x", "args": ["1"]},
        {"kind": "arithmetic"},
        {"kind": "arithmetic", "args": ["1"], "extra": 1},
        {"kind": "arithmetic", "args": ["\\u0000"]},
    ):
        r = post(bad)
        assert r.status == 400 and json.loads(r.body)["code"] == "invalid_request"
    assert h.call("GET", "/v1/compute", version="1.1", headers={H: "1.1"}).status == 405  # API 1.1: a wrong method is method_not_allowed
    assert "SECRET-EXPR-77" not in "\\n".join([*h.w.lines, *(r.getMessage() for r in caplog.records)])
    post({"kind": "arithmetic", "args": ["SECRET-EXPR-77"]})
    assert "SECRET-EXPR-77" not in "\\n".join([*h.w.lines, *(r.getMessage() for r in caplog.records)])


@pytest.mark.parametrize(
    ("kind", "args", "value", "approximate"),
    [
        ("arithmetic", ["10 ^ 40 / 3"], "1" + "0" * 40 + "/3", "3" * 40 + ".333333"),
        ("arithmetic", ["-(10 ^ 40) / 3"], "-1" + "0" * 40 + "/3", "-" + "3" * 40 + ".333333"),
        ("add_months", ["9999-11-30", "1"], "9999-12-30", None),
    ],
)
def test_compute_through_the_signed_route_handles_large_rationals_and_the_last_calendar_month(h, kind, args, value, approximate):
    result = h.call("POST", "/v1/compute", {"kind": kind, "args": args}, version="1.1", headers={H: "1.1"})
    assert result.status == 200
    assert json.loads(result.body) == {"kind": kind, "value": value, "approximate": approximate, "exact": approximate is None, "clamped": False}


def test_news_briefing_is_owner_only_and_does_not_invent_live_coverage(tmp_path):
    path = "/v1/interests/news"
    world = World(tmp_path, [])
    world.clock.now = datetime(2026, 12, 12, tzinfo=UTC)
    owner = Harness(world)
    status, payload = owner.json("GET", path, version="1.1")
    assert status == 200 and payload["catalogue_through"] == "2026-12-12"
    assert len(payload["stories"]) == 2
    assert owner.json("GET", path, sign=False, version="1.1")[0] == 401
    assert Harness(world, owner=False).json("GET", path, version="1.1")[0] == 403
    world.clock.now = datetime(2027, 2, 1, tzinfo=UTC)
    assert owner.json("GET", path, version="1.1") == (200, {"catalogue_through": "2026-12-12", "omitted": 0, "stories": []})


def test_home_energy_signed_owner_route_uses_live_grant_and_fails_closed(tmp_path):
    class EnergyBridge:
        def __init__(self):
            self.reads = []
            self.report = {
                "starts_at": "2026-10-25T00:00:00+02:00", "ends_at": "2026-10-26T00:00:00+01:00", "intervals": [
                    {"starts_at": "2026-10-25T00:00:00+02:00", "ends_at": "2026-10-25T02:00:00+01:00", "energy_wh": 605, "quality": "measured"},
                ],
            }  # fmt: skip

        def check(self, credentials):
            return "ok"

        def read(self, scope, credentials):
            self.reads.append(scope)
            return self.report

        def act(self, action, payload, credentials):
            pytest.fail("The energy report must never trigger a connector action.")

    world = World(tmp_path, [])
    bridge = EnergyBridge()
    hub = ConnectorHub(ActionGateway(world.clock), MemorySecrets(), {"home": bridge})
    owner, phone = Harness(world), Harness(world, owner=False)
    owner.api._connectors = phone.api._connectors = hub
    path = "/v1/home/energy"
    connect = "/v1/connectors/home/connect"
    disconnect = "/v1/connectors/home/disconnect"
    fields = {"fields": {"address": "http://synthetic.invalid", "token": "fixture"}}
    absent = {"status": "not_connected", "summary": None}

    assert owner.json("GET", path, version="1.1") == (200, absent)
    assert owner.json("GET", path, sign=False, version="1.1")[0] == 401
    assert phone.json("GET", path, version="1.1")[0] == 403
    assert phone.json("POST", connect, fields, version="1.1")[0] == 403
    assert owner.json("GET", path, version="1.0")[0] == 404
    assert bridge.reads == []
    status, connector = owner.json("POST", connect, fields, version="1.1")
    assert status == 200 and connector["state"] == "connected"
    assert bridge.reads == []

    status, result = owner.json("GET", path, version="1.1")
    assert status == 200 and result["status"] == "available"
    assert result["summary"]["measured_wh"] == 605
    assert result["summary"]["measured_seconds"] == 10_800
    assert result["summary"]["missing_seconds"] == 79_200
    assert bridge.reads == ["energy"]

    assert "comparison" not in result["summary"]  # incomplete coverage must not imply a comparison
    midpoint = "2026-10-25T11:30:00+01:00"
    bridge.report["intervals"] = [
        {"starts_at": bridge.report["starts_at"], "ends_at": midpoint, "energy_wh": 1000, "quality": "measured"},
        {"starts_at": midpoint, "ends_at": bridge.report["ends_at"], "energy_wh": 1500, "quality": "measured"},
    ]
    status, measured = owner.json("GET", path, version="1.1")
    assert status == 200 and measured["summary"]["comparison"] == {
        "split_at": "2026-10-25T10:30:00+00:00",
        "earlier_wh": 1000,
        "later_wh": 1500,
    }
    world.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    epoch = int(datetime.fromisoformat(midpoint).timestamp())
    compared_path = f"{path}?change_at={epoch}"
    status, payload = owner.json("GET", compared_path, version="1.1")
    assert status == 200
    assert payload["summary"]["change_comparison"] == {**measured["summary"]["comparison"], "duration_seconds": 45_000}
    reads_before = list(bridge.reads)
    assert owner.json("GET", compared_path + "&change_at=0", version="1.1")[0] == 400
    assert owner.json("GET", path + "?change_at=9999999999", version="1.1")[0] == 400
    assert phone.json("GET", compared_path, version="1.1")[0] == 403
    assert bridge.reads == reads_before

    bridge.report = {}
    assert owner.json("GET", path, version="1.1") == (200, {"status": "unavailable", "summary": None})
    assert owner.json("POST", disconnect, version="1.1")[0] == 200
    assert owner.json("GET", path, version="1.1") == (200, absent)
    assert bridge.reads == ["energy", "energy", "energy", "energy"]


def test_governed_memory_owner_correction_reopen_and_deletion_through_signed_handler(tmp_path):
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    path = tmp_path / "memory.db"
    original = "Synthetic memory about the Garnet anchor"
    replacement = "Corrected synthetic memory about the Indigo anchor"
    first = MemoryStore(path, KEY, world.clock)
    owner.api._memory = phone.api._memory = first
    try:
        assert phone.json("POST", "/v1/memory/remember", {"text": original}, version="1.1")[0] == 403
        assert owner.json("POST", "/v1/memory/search", {"query": ""}, version="1.0")[0] == 404
        status, created = owner.json("POST", "/v1/memory/remember", {"text": original}, version="1.1")
        assert status == 201
        key = created["memory_id"]
        change = {"memory_id": key, "expected_version": 1, "text": replacement}
        assert owner.json("POST", "/v1/memory/correct", change, version="1.1")[0] == 200
        assert owner.json("POST", "/v1/memory/correct", change, version="1.1")[0] == 409
        assert phone.json("POST", "/v1/memory/search", {"query": ""}, version="1.1")[0] == 403
    finally:
        first.close()
    second = MemoryStore(path, KEY, world.clock)
    owner.api._memory = second
    try:
        assert owner.json("POST", "/v1/memory/search", {"query": "Garnet"}, version="1.1")[1]["items"] == []
        status, found = owner.json("POST", "/v1/memory/search", {"query": "Indigo"}, version="1.1")
        assert status == 200
        (current,) = found["items"]
        assert (current["memory_id"], current["text"], current["history"][0]["text"]) == (key, replacement, original)
        govern_erasure(owner)
        status, receipt = approved_delete(owner, {"memory_ids": [key]})
        assert status == 200 and receipt["deleted"] == [key] and receipt["versions_removed"] == 2 and receipt["residual_copies"] == "none"
        assert owner.json("POST", "/v1/memory/search", {"query": ""}, version="1.1")[1]["items"] == []
        audit = owner.json("GET", "/v1/memory/deletions", version="1.1")[1]
        assert audit["items"] == [{"memory_id": key, "deleted_at": receipt["deleted_at"], "versions_removed": 2, "reason": "owner_request"}]
        assert all(text not in "\n".join(world.lines) for text in (original, replacement))
    finally:
        second.close()


def test_briefing_schedule_in_the_dst_gap_can_only_be_set_and_read_by_the_owner(tmp_path):
    world = World(tmp_path, [])
    world.clock.now = datetime(2026, 3, 29, 0, 45, tzinfo=UTC)
    tz = ZoneInfo("Europe/Amsterdam")
    sources = BriefingSources(records=lambda: [("notes", "synthetic-brief-deadline", "Synthetic DST deadline", {"due": "2026-03-29T10:00:00+02:00"})])
    briefing = BriefingService(tmp_path, sources, world.clock, tz=tz)
    owner, phone = Harness(world), Harness(world, owner=False)
    owner.api._briefing = phone.api._briefing = briefing
    schedule = {"schedule": {"cadence": "daily", "hour": 2, "minute": 30}}
    assert phone.json("POST", "/v1/briefing/schedule", schedule, version="1.1")[0] == 403
    assert phone.json("GET", "/v1/briefing", version="1.1")[0] == 403
    status, planned = owner.json("POST", "/v1/briefing/schedule", schedule, version="1.1")
    assert status == 200 and planned["next_at"] == "2026-03-29T01:30:00+00:00"
    assert briefing.tick() is None
    world.clock.now = datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    produced = briefing.tick()
    assert produced is not None
    restarted = BriefingService(tmp_path, sources, world.clock, tz=tz)
    owner.api._briefing = restarted
    assert restarted.tick() is None
    status, loaded = owner.json("GET", "/v1/briefing", version="1.1")
    assert status == 200 and loaded["latest"]["id"] == produced
    deadlines = next(s for s in loaded["latest"]["sections"] if s["area"] == "deadlines")
    assert [item["title"] for item in deadlines["items"]] == ["Synthetic DST deadline"]
    stored = (tmp_path / "briefing.json").read_text()
    assert "Synthetic DST deadline" not in stored and "synthetic-brief-deadline" not in stored
    assert {item["area"] for item in loaded["latest"]["skipped"]} >= {"weather", "travel_updates"}


def test_coverage_freezes_each_source_before_generation_and_withdrawal_removes_details(h, monkeypatch):
    core = h.w.service
    original = core._model.generate
    core._d.coverage["documents"] = lambda: report(searched=1, total=4, pending=3)

    def complete_and_grow(*args, **kwargs):
        if h.w.retriever.calls:  # the planning call comes before the search; the index grows only once the sources were read
            core._d.coverage["documents"] = lambda: report(searched=10, total=10)
        return original(*args, **kwargs)

    monkeypatch.setattr(core._model, "generate", complete_and_grow)
    tid = done(h)
    path = f"/v1/tasks/{tid}/answer"
    status, result = h.json("GET", path, version="1.1")
    assert status == 200 and result["coverage"]["searched"] == 1
    assert result["coverage"]["sources"] == [{"source_type": "documents", "state": "indexing", "searched": 1, "total": 4}]
    assert "indexing_incomplete" in result["limitations"]
    h.w.grants._grants[:] = []
    _, safe = h.json("GET", path, version="1.1")
    assert not safe["coverage"].get("sources") and safe["coverage"]["searched"] == 0


def test_privacy_preview_finds_corrected_source_links_after_withdrawal_without_text(tmp_path):
    w = World(tmp_path, [])
    owner, phone = Harness(w), Harness(w, owner=False)
    allowed = True
    source = "synthetic-source-ref"
    store = MemoryStore(tmp_path / "linked-memory.db", KEY, w.clock, known_source=lambda key: allowed and key == source)
    owner.api._memory = phone.api._memory = store
    govern_erasure(owner)
    try:
        private = store.remember("Barely visible initial fact", source={"source_id": source})
        fixed = store.correct(private["memory_id"], private["version"], "Corrected private fact")
        unlinked = store.remember("Other owner statement")
        allowed = False
        path, body = "/v1/memory/privacy-preview", {"source_id": source}
        assert phone.json("POST", path, body, version="1.1")[0] == 403
        assert owner.json("POST", path, body, sign=False, version="1.1")[0] == 401
        status, preview = owner.json("POST", path, body, version="1.1")
        assert status == 200 and preview["memory_ids"] == [fixed["memory_id"]] and not preview["truncated"]
        assert len(preview["snapshot"]) == 64 and "private fact" not in str(preview)
        assert store.get(unlinked["memory_id"])["text"] == "Other owner statement"
        deletion_request = {"memory_ids": preview["memory_ids"], "review": {"source_id": source, "snapshot": preview["snapshot"]}}
        assert phone.json("POST", "/v1/memory/delete", deletion_request, version="1.1")[0] == 403
        stale = {**deletion_request, "memory_ids": [unlinked["memory_id"]]}
        assert approved_delete(owner, stale)[0] == 409
        allowed = True
        store.correct(fixed["memory_id"], fixed["version"], "Changed after review")
        assert approved_delete(owner, deletion_request)[0] == 409
        allowed = False
        current = owner.json("POST", path, body, version="1.1")[1]
        assert current["memory_ids"] == preview["memory_ids"] and current["snapshot"] != preview["snapshot"]
        deletion_request["review"]["snapshot"] = current["snapshot"]
        reply, deletion = approved_delete(owner, deletion_request)
        assert reply == 200 and deletion["versions_removed"] == 3 and deletion["residual_copies"] == "none"
        assert owner.json("POST", path, body, version="1.1")[1]["memory_ids"] == []
    finally:
        store.close()


def test_signed_answer_does_not_promote_unsupported_denomination_to_completed(h):
    h.w.model.answer_text = "The total due is 1250.50 USD."
    task_id = done(h)
    assert h.w.service._d.store.record(task_id)["state"] == "partially_completed"
    reply = h.call("GET", f"/v1/tasks/{task_id}/answer", version="1.1")
    body = json.loads(reply.body)
    assert reply.status == 200 and body["verification"]["status"] == "partially_verified"
    assert body["verification"]["unproven_figures"] == [1250.50] and "figures_unproven" in body["limitations"]
    contracts.validate("AnswerEnvelope", body, "1.1")


def test_private_memory_can_save_the_exact_inspected_citation_and_keep_its_provenance_after_correction(h, tmp_path):
    key, path = KEY + "m", tmp_path / "cited-memory.db"
    govern_erasure(h)
    grant_id = grant("documents")["grant_id"]
    task = done(h)
    status, passage = h.json("GET", f"/v1/tasks/{task}/citations/0", version="1.1")
    assert status == 200 and passage["why"]["checked"]
    evidence = passage["evidence"]
    binding = [grant_id]

    def source_binding(source_id):
        current = h.w.sources.get(source_id)
        return (binding[0], current.version_sha256) if current else None

    owner_path = "/v1/memory/remember"
    h.api._memory = store = MemoryStore(path, key, h.w.clock, source_binding=source_binding)
    phone = Harness(h.w, owner=False)
    phone.api._memory = store
    payload = {
        "text": "My synthetic note about the total",
        "citation": {"task_id": task, "citation_index": 0, "expected_version": evidence["version_sha256"]},
    }
    try:
        assert phone.json("POST", owner_path, payload, version="1.1")[0] == 403
        assert h.json("POST", owner_path, payload | {"source": {"source_id": evidence["source_id"]}}, version="1.1")[0] == 400
        assert h.json("POST", owner_path, payload | {"citation": payload["citation"] | {"expected_version": "0" * 64}}, version="1.1")[0] == 409
        binding[0] = "grant-documents-replacement"
        assert h.json("POST", owner_path, payload, version="1.1")[0] == 403
        assert store.search("")["items"] == []
        binding[0] = grant_id
        status, saved = h.json("POST", owner_path, payload, version="1.1")
        assert status == 201
        proof = saved["provenance"]
        preview = {"memory_id": saved["memory_id"], "version": 1}
        source_path = "/v1/memory/source"
        assert phone.json("POST", source_path, preview, version="1.1")[0] == 403
        assert h.json("POST", source_path, preview | {"source_id": evidence["source_id"]}, version="1.1")[0] == 400
        assert h.json("POST", source_path, preview, version="1.1") == (
            200,
            {"text": passage["text"], "location": passage["location"], "evidence": evidence, "truncated": False},
        )
        assert proof == {"kind": "source", "source_id": evidence["source_id"], "location": "page 1", "evidence": evidence}
        correction = {"text": "My updated synthetic note", "memory_id": saved["memory_id"], "expected_version": 1}
        status, result = h.json("POST", "/v1/memory/correct", correction, version="1.1")
        assert status == 200 and result["provenance"] == {"kind": "owner_correction"} and result["history"][0]["provenance"] == proof
    finally:
        store.close()

    h.api._memory = store = MemoryStore(path, key, h.w.clock, source_binding=source_binding)
    try:
        assert store.get(saved["memory_id"])["history"][0]["provenance"] == proof
        assert h.json("POST", source_path, preview, version="1.1")[0] == 200
        assert h.json("POST", source_path, preview | {"version": 2}, version="1.1")[0] == 404
        current = h.w.sources.get(evidence["source_id"])
        assert current is not None
        h.w.sources.sources[current.source_id] = dataclasses.replace(current, text=current.text + " Revised.")
        assert h.json("POST", "/v1/memory/search", {"query": ""}, version="1.1")[1]["items"] == []
        assert h.json("POST", owner_path, payload, version="1.1")[0] != 201
        assert h.json("POST", source_path, preview, version="1.1")[0] == 404
        deleted = approved_delete(h, {"memory_ids": [saved["memory_id"]]})
        assert deleted[0] == 200 and deleted[1]["versions_removed"] == 2
        assert not any(payload["text"] in line for line in h.w.lines)
    finally:
        store.close()


def test_explicit_citation_context_is_owner_only_and_cannot_cross_the_cited_page(h, monkeypatch):
    from conftest import DOC_PAGE1, passage

    source = h.w.sources.get("doc00001")
    start = DOC_PAGE1.index("1250.50")
    end = start + len("1250.50")
    monkeypatch.setattr(h.w.retriever, "search", lambda *_: [passage(source, start, end, {"kind": "page", "page": 1})])
    h.w.model.answer_text = "1250.50"
    tid = done(h)
    route = f"/v1/tasks/{tid}/citations/0"
    assert h.json("GET", route, version="1.1")[0] == 200
    assert "context" not in h.json("GET", route, version="1.1")[1]
    result = h.json("GET", route + "?context=1", version="1.1")
    assert result[0] == 200 and result[1]["context"] == {
        "before": DOC_PAGE1[:start],
        "after": DOC_PAGE1[end:] + "\n",
        "earlier_omitted": False,
        "later_omitted": False,
    }
    assert h.json("GET", route + "?context=1&context=1", version="1.1")[0] == 400
    phone = Harness(h.w, owner=False)
    assert phone.json("GET", route + "?context=1", version="1.1")[0] == 403
    h.w.grants.grants_for("documents")[0]["revoked"] = True
    assert h.json("GET", route + "?context=1", version="1.1")[0] == 403


def test_citation_context_contains_only_the_same_message_part_and_discloses_bounds():
    from conftest import evidence, source

    from atlas_core.evidence import CitationError, preview_context

    header, body = "Other person: NEVER ADJACENT", "b" * 1000 + "anchor" + "å" * 1000
    full = header + "\n" + body
    start, body_start = full.index("anchor"), len(header) + 1
    msg = source("mail-1", "mail", full, parts={"headers": (0, len(header)), "body": (body_start, len(full))})
    ref = evidence(msg, start, start + 6, {"kind": "message_part", "message_part": "body"})
    assert preview_context(ref, msg) == {"before": "b" * 800, "after": "å" * 800, "earlier_omitted": True, "later_omitted": True}
    loose = evidence(msg, body_start, body_start + 2)
    assert preview_context(loose, msg)["before"] == ""
    with pytest.raises(CitationError, match="stale"):
        preview_context(ref, dataclasses.replace(msg, text=full + "!"))


def test_typed_record_preview_preserves_the_original_version_and_omits_other_records():
    from conftest import evidence, source

    from atlas_core.evidence import preview_context
    from atlas_core.explain import location

    row = "record: Bus pass\namount: 240.00\ncurrency: EUR"
    item = source("typed-finance-1", "finance", row, parts={"body": (0, len(row))})
    start = row.index("240.00")
    ref = evidence(item, start, start + len("240.00"))
    context = preview_context(ref, item)
    assert location(ref, item) == {"kind": "record_fields", "fields": ["amount"]}
    assert context["before"] + "240.00" + context["after"] == row
    assert not context["earlier_omitted"] and not context["later_omitted"]


def test_memory_source_withdrawn_during_preview_is_not_delivered(h, tmp_path, monkeypatch):
    grant_id = grant("documents")["grant_id"]
    task = done(h)
    _, passage = h.json("GET", f"/v1/tasks/{task}/citations/0", version="1.1")
    ref = passage["evidence"]
    binding = [(grant_id, ref["version_sha256"])]
    h.api._memory = store = MemoryStore(tmp_path / "cited-memory.db", KEY, h.w.clock, source_binding=lambda _: binding[0])
    try:
        posted = {"text": "Private synthetic note", "citation": {"task_id": task, "citation_index": 0, "expected_version": ref["version_sha256"]}}
        status, saved = h.json("POST", "/v1/memory/remember", posted, version="1.1")
        assert status == 201
        resolve_preview = h.w.service.saved_memory_source

        def withdraw(evidence):
            result = resolve_preview(evidence)
            binding[0] = None
            return result

        monkeypatch.setattr(h.w.service, "saved_memory_source", withdraw)
        response = h.json("POST", "/v1/memory/source", {"memory_id": saved["memory_id"], "version": 1}, version="1.1")
        assert response[0] == 404 and "text" not in response[1]
    finally:
        store.close()


def test_signed_exact_calculator_reports_basis_without_model_evidence_or_logging_private_inputs(h):
    before = len(h.w.model.calls)
    route = "/v1/compute"
    status, converted = h.json("POST", route, {"kind": "convert", "args": ["0", "c", "f"], "explain": True}, version="1.1")
    assert status == 200 and converted["value"] == "32" and converted["basis"]["addend"] == "32"
    status, priced = h.json("POST", route, {"kind": "apply_rate", "args": ["99087.123456", "EUR", "JPY", "2.5", "2026-12-18"]}, version="1.1")
    assert status == 200 and priced["value"] == "247717.80864"
    assert priced["basis"]["rule"] == "owner_dated_rate"
    previous = h.json("POST", route, {"kind": "arithmetic", "args": ["1/3"]}, version="1.1")
    assert previous == (200, {"kind": "arithmetic", "value": "1/3", "exact": False, "approximate": "0.333333", "clamped": False})
    invalid = {"kind": "apply_rate", "args": ["1", "EUR", "JPY", "live", "2026-12-18"]}
    assert h.json("POST", route, invalid, version="1.1")[0] == 400
    assert len(h.w.model.calls) == before and not h.w.retriever.calls
    assert all("99087.123456" not in line for line in h.w.lines)


def test_owner_pauses_and_resumes_an_agent_run_over_api_1_1_and_a_paired_device_is_refused(tmp_path):
    # UC-004 / UC-030: POST /v1/agent-runs/{id}/pause and /resume; API 1.1 only, owner only, the reply is the run state and nothing else.
    world = World(tmp_path, [grant("documents")])
    owner, phone = Harness(world), Harness(world, owner=False)
    status, created = owner.json("POST", "/v1/tasks", request(key="agent-run-pause-0001"), version="1.1")
    assert status == 201
    task_id = created["task_id"]
    pause, resume = f"/v1/agent-runs/{task_id}/pause", f"/v1/agent-runs/{task_id}/resume"

    assert owner.json("POST", pause, version="1.0")[0] == 404  # the route exists in 1.1 only
    assert owner.json("POST", pause, sign=False, version="1.1")[0] == 401
    assert owner.json("GET", pause, version="1.1")[0] == 405
    assert owner.json("POST", pause, {"paused": True}, version="1.1")[0] == 400  # no body is accepted
    assert phone.json("POST", pause, version="1.1")[0] == 403  # a paired device never pauses the owner's run
    assert phone.json("POST", resume, version="1.1")[0] == 403
    assert world.service._d.store.is_paused(task_id) is False

    assert owner.json("POST", pause, version="1.1") == (200, {"task_id": task_id, "state": created["state"], "paused": True})
    assert world.service._d.store.is_paused(task_id) is True
    assert owner.json("POST", pause, version="1.1")[1]["paused"] is True  # repeating a pause is safe
    assert owner.json("POST", resume, version="1.1") == (200, {"task_id": task_id, "state": created["state"], "paused": False})
    assert world.service._d.store.is_paused(task_id) is False

    _, plain = owner.json("POST", "/v1/tasks", request(key="idem-key-pause-0002"), version="1.1")
    assert owner.json("POST", f"/v1/agent-runs/{plain['task_id']}/pause", version="1.1")[0] == 404  # not an agent run
    assert owner.json("POST", "/v1/agent-runs/agent-unknown-0001/pause", version="1.1")[0] == 404


def test_follow_0_returns_the_events_so_far_as_one_complete_reply_instead_of_a_held_stream(h):
    status, created = h.json("POST", "/v1/tasks", request(), version="1.1")
    assert status == 201
    queued = h.call("GET", f"/v1/tasks/{created['task_id']}/events?after=0&follow=0", version="1.1")
    assert queued.status == 200 and queued.stream is None and queued.headers["content-type"] == "text/event-stream"  # answered at once, task unfinished
    assert h.call("GET", f"/v1/tasks/{created['task_id']}/events?after=0&follow=2", version="1.1").status == 400
    tid = done(h)
    reply = h.call("GET", f"/v1/tasks/{tid}/events?after=0&follow=0", version="1.1").for_delivery()
    events = [json.loads(x[6:]) for x in reply.body.decode().splitlines() if x.startswith("data: ")]
    assert reply.stream is None and any(e["type"] == "final" for e in events)


def test_1_1_takes_a_message_naming_no_source_answers_it_and_reads_nothing(h):
    empty = {**request(), "source_scope": []}
    assert h.call("POST", "/v1/tasks", empty).status == 400  # the frozen 1.0 still needs a source
    status, made = h.json("POST", "/v1/tasks", empty, version="1.1", headers={H: "1.1"})
    assert status == 201 and made["source_scope"] == [] and made["state"] == "queued"
    record = h.w.service.run(made["task_id"])
    assert record["policy_decision"]["permitted_source_types"] == []
    status, answer = h.json("GET", f"/v1/tasks/{made['task_id']}/answer", version="1.1", headers={H: "1.1"})
    assert status == 200 and answer["citations"] == [] and h.w.service._d.store.checkpoint(made["task_id"])[1].get("passages", []) == []


def test_a_source_that_was_never_allowed_is_still_refused_with_the_step_the_phone_reads(h):
    status, made = h.json("POST", "/v1/tasks", {**request(), "source_scope": ["mail"]}, version="1.1", headers={H: "1.1"})
    assert status == 201 and made["next_step"] == "regrant_source"
