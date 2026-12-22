"""Trip preparation stays on the owner's trip, is reversible, and survives a restart."""

import json

import pytest
from conftest import signed
from test_operations_api import OpsWorld

from atlas_core.api import Request

TRIP = {"id": "trip-one", "title": "Sample trip", "date": "2026-12-29", "fields": {"starts": "2026-12-29T10:00:00Z", "booking": "SAMPLE-REF"}}


def call(world, core, method, path, body=None, *, device=False):
    key = world.device_key if device else world.key
    name = "phone-device-0001" if device else "client-mac-0001"
    encoded = json.dumps(body).encode() if body is not None else b""
    headers = signed(key, method, path, encoded, world.clock(), client=name, version="1.1")
    response = core.api.handle(Request(method, path, headers, encoded))
    return response.status, json.loads(response.body)


def action(world, core, name, payload, token, *, device=False):
    return call(
        world, core, "POST", "/v1/actions", {"action": name, "payload": payload, "idempotency_key": "test-key-" + token.replace(".", "-")}, device=device
    )


def trip(world, core):
    status, result = call(world, core, "GET", "/v1/records/travel")
    assert status == 200 and len(result["records"]) == 1
    return result["records"][0]


def test_trip_review_change_survives_restart_and_can_be_undone(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert action(world, core, "travel.create", TRIP, "make-trip")[1]["status"] == "done"
        first = trip(world, core)
        assert first["fields"] == TRIP["fields"] and first["version"] == 1
        check = {"id": "trip-one", "expected_version": 1, "fields": {"route_checked": "yes"}}
        assert action(world, core, "travel.edit", check, "phone-change", device=True)[0] == 403
        _, outcome = action(world, core, "travel.edit", check, "route-check")
        assert outcome["status"] == "done" and outcome["category"] is None
        assert trip(world, core)["fields"] == {**TRIP["fields"], "route_checked": "yes"}
        assert core.close()
        core = world.build()
        assert trip(world, core)["fields"] == {**TRIP["fields"], "route_checked": "yes"}
        _, undone = call(world, core, "POST", "/v1/actions/undo", {"action_id": outcome["action_id"]})
        assert undone["status"] == "done" and trip(world, core)["fields"] == TRIP["fields"]
        assert world.sent == [] and world.erased == []
    finally:
        world.close()


def test_trip_review_refuses_conflicting_invalid_and_wrong_domain_changes(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert action(world, core, "travel.create", TRIP, "make-trip")[1]["status"] == "done"
        change = {"id": "trip-one", "expected_version": 1, "fields": {"budget_checked": "yes"}}
        assert action(world, core, "travel.edit", change, "budget")[1]["status"] == "done"
        assert action(world, core, "travel.edit", {**change, "fields": {"stay_checked": "yes"}}, "stale")[1]["status"] != "done"
        invalid = {**change, "expected_version": 2, "fields": {"route_checked": "verified by Atlas"}}
        assert action(world, core, "travel.edit", invalid, "invalid")[1]["status"] != "done"
        wrong_trip = {"id": "trip-one", "expected_version": 2}
        for wrong, payload in (("notes.edit", {**wrong_trip, "title": "Different area"}), ("calendar.archive", wrong_trip)):
            status, outcome = action(world, core, wrong, payload, wrong)
            assert status == 200 and outcome["status"] != "done" and outcome["code"] == "not_found"
        current = trip(world, core)
        assert current["fields"] == {**TRIP["fields"], "budget_checked": "yes"} and current["version"] == 2
    finally:
        world.close()


def test_receipts_show_only_the_latest_trip_change_as_undoable_after_restart(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        _, added = action(world, core, "travel.create", TRIP, "make-trip")
        check = {"id": "trip-one", "expected_version": 1, "fields": {"route_checked": "yes"}}
        _, edited = action(world, core, "travel.edit", check, "route-check")
        assert added["status"] == edited["status"] == "done"
        assert core.close()
        core = world.build()
        receipt_path = "/v1/actions/receipts"
        status, result = call(world, core, "GET", receipt_path)
        assert status == 200 and call(world, core, "GET", receipt_path, device=True)[0] == 403
        assert [(r["action_id"], r["undo"]) for r in result["receipts"]] == [(edited["action_id"], "available"), (added["action_id"], "unavailable")]
        assert TRIP["fields"]["booking"] not in json.dumps(result)
        _, blocked = call(world, core, "POST", "/v1/actions/undo", {"action_id": added["action_id"]})
        assert blocked["status"] == "refused" and blocked["code"] == "undo_conflict"
        assert trip(world, core)["fields"]["route_checked"] == "yes"
        _, undone = call(world, core, "POST", "/v1/actions/undo", {"action_id": edited["action_id"]})
        assert undone["status"] == "done"
        assert core.close()
        core = world.build()
        _, result = call(world, core, "GET", receipt_path)
        assert [(r["action_id"], r["undo"]) for r in result["receipts"]] == [(edited["action_id"], "undone"), (added["action_id"], "available")]
    finally:
        world.close()


def test_calendar_saves_explicit_fold_ends_and_reports_only_real_overlaps(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        path = "/v1/calendar/resolve-local-time"
        local = {"local_minute": "2024-10-27T02:30", "time_zone": "Europe/Amsterdam"}
        status, preview = call(world, core, "POST", path, local)
        assert status == 200 and preview["state"] == "ambiguous"
        first, second = [choice["utc"] for choice in preview["choices"]]

        def save(key, title, start, end):
            payload = {"id": key, "title": title, "date": start, "fields": {"starts": start, "ends": end}}
            return action(world, core, "calendar.create", payload, key)[1]

        assert save("inverted", "Wrong order", second, first)["code"] == "bad_time_range"
        assert save("fold", "Night journey", first, second)["status"] == "done"
        assert save("duplicate", " night JOURNEY ", "2024-10-27T02:30:00+02:00", second)["status"] == "done"
        assert save("moment", "Instant only", "2024-10-27T01:00:00Z", "2024-10-27T01:00:00Z")["status"] == "done"
        assert save("inside", "Conflicting appointment", "2024-10-27T01:00:00Z", "2024-10-27T01:20:00Z")["status"] == "done"
        status, rows = call(world, core, "GET", "/v1/records/calendar")
        assert status == 200 and len(rows["records"]) == 4
        after_fold = next(r["fields"] for r in rows["records"] if r["id"] == "fold")
        assert after_fold == {"starts": first, "ends": second}
        status, attention = call(world, core, "GET", "/v1/attention")
        assert status == 200
        assert {x["key"] for x in attention["items"]} == {"duplicate:duplicate:fold", "conflict:duplicate:inside", "conflict:fold:inside"}
    finally:
        world.close()


def test_calendar_does_not_invent_an_end_for_legacy_invalid_times(tmp_path):
    from atlas_core.records import Record

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        # Seed the shape written before offset validation. Reading legacy records remains supported.
        start = "2024-10-27T01:00:00Z"
        legacy = Record("legacy", "calendar", start, "Legacy time", {"starts": start, "ends": "2024-10-27T02:05:00"})
        assert core.edits is not None
        core.edits._write("create", None, legacy, False, 1, "migration")
        for key, title, offset in (("normal", "No end supplied", "01:05"), ("inside", "Later appointment", "01:15")):
            when = f"2024-10-27T{offset}:00Z"
            payload = {"id": key, "title": title, "date": when, "fields": {"starts": when}}
            assert action(world, core, "calendar.create", payload, key)[1]["status"] == "done"
        status, attention = call(world, core, "GET", "/v1/attention")
        assert status == 200 and [x["key"] for x in attention["items"]] == ["conflict:inside:normal"]
        assert call(world, core, "GET", "/v1/records/calendar")[1]["records"][-1]["fields"] == dict(legacy.fields)
    finally:
        world.close()


def test_paired_phone_cannot_read_owner_diagnostics(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert call(world, core, "GET", "/v1/diagnostics", device=True)[0] == 403
        assert call(world, core, "GET", "/v1/diagnostics")[0] == 200
    finally:
        world.close()


def test_signed_inventory_edits_enforce_version_and_clear_saved_deadlines(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        made = {"id": "monitor", "title": "Monitor", "date": "2026-12-14", "fields": {"return_by": "2026-12-31", "location": "Study"}}
        assert action(world, core, "inventory.create", made, "add-inventory")[1]["status"] == "done"
        edit = {"id": "monitor", "expected_version": 1, "fields": {"return_by": "", "location": "Living room"}}
        assert action(world, core, "inventory.edit", edit, "move-inventory")[1]["status"] == "done"
        assert action(world, core, "inventory.edit", edit, "stale-inventory")[1]["code"] == "conflict"
        _, listed = call(world, core, "GET", "/v1/records/inventory")
        assert [(row["version"], row["fields"]) for row in listed["records"]] == [(2, edit["fields"])]
    finally:
        world.close()


def test_administration_is_owner_only_and_deadlines_disappear_on_resolution(tmp_path):
    from datetime import UTC, datetime

    from atlas_core.briefing import upcoming_sections

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        made = {"id": "sample-letter", "title": "Sample renewal", "date": "2026-12-14",
                "fields": {"status": "open", "due_on": "2026-12-15", "issuer": "Sample office", "response_draft": "A private draft."}}  # fmt: skip
        assert action(world, core, "admin.create", made, "add-admin")[1]["status"] == "done"
        assert call(world, core, "GET", "/v1/records/admin", device=True)[0] == 403
        assert call(world, core, "GET", "/v1/briefing", device=True)[0] == 403
        assert core.edits is not None

        def deadlines():
            rows = [(s.record.domain, s.record.record_id, s.record.title, s.record.fields) for s in core.edits.in_domain("admin")]
            return upcoming_sections(rows, datetime(2026, 12, 14, tzinfo=UTC), "daily", UTC)["deadlines"]["items"]

        assert [d["title"] for d in deadlines()] == ["Administrative deadline 2026-12-15: Sample renewal"]
        _, done = action(world, core, "admin.edit", {"id": "sample-letter", "expected_version": 1, "fields": {"status": "resolved"}}, "resolve-admin")
        assert done["status"] == "done" and deadlines() == []
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": done["action_id"]})[1]["status"] == "done"
        assert len(deadlines()) == 1 and world.sent == []
        assert "private draft" not in str(deadlines())
    finally:
        world.close()


def test_project_dependencies_are_local_versioned_and_block_cycles_and_early_completion(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        for name, dependency in (("prepare", ""), ("deliver", "prepare")):
            item = {"id": name, "title": name, "date": "2026-12-14", "fields": {"status": "open", "blocked_by": dependency}}
            assert action(world, core, "projects.create", item, f"create-{name}")[1]["status"] == "done"
        _, loop = action(world, core, "projects.edit", {"id": "prepare", "expected_version": 1, "fields": {"blocked_by": "deliver"}}, "project-loop")
        assert loop["code"] == "dependency_cycle"
        early = {"id": "deliver", "expected_version": 1, "fields": {"status": "resolved"}}
        assert action(world, core, "projects.edit", early, "project-early")[1]["code"] == "dependency_open"
        complete_first = {**early, "id": "prepare"}
        assert action(world, core, "projects.edit", complete_first, "project-first")[1]["status"] == "done"
        assert action(world, core, "projects.edit", early, "project-last")[1]["status"] == "done"
        assert call(world, core, "GET", "/v1/records/projects", device=True)[0] == 403
        assert world.sent == []
    finally:
        world.close()


def test_undo_will_not_reintroduce_a_project_cycle(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        for name, dependency in (("prepare", ""), ("deliver", "prepare")):
            item = {"id": name, "title": name, "date": "2026-12-14", "fields": {"status": "open", "blocked_by": dependency}}
            assert action(world, core, "projects.create", item, f"create-{name}")[1]["status"] == "done"
        _, removed = action(world, core, "projects.edit", {"id": "deliver", "expected_version": 1, "fields": {"blocked_by": ""}}, "unlink-project")
        _, reversed_link = action(world, core, "projects.edit", {"id": "prepare", "expected_version": 1, "fields": {"blocked_by": "deliver"}}, "reverse-link")
        assert removed["status"] == reversed_link["status"] == "done"
        _, undone = call(world, core, "POST", "/v1/actions/undo", {"action_id": removed["action_id"]})
        assert undone["status"] != "done"
        _, rows = call(world, core, "GET", "/v1/records/projects")
        assert {r["id"]: r["fields"]["blocked_by"] for r in rows["records"]} == {"prepare": "deliver", "deliver": ""}
    finally:
        world.close()


def test_personal_commitments_keep_preferences_and_drafts_private(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        made = {"id": "occasion", "title": "Sample occasion", "date": "2026-12-14",
                "fields": {"person": "Sample Person", "status": "open", "due_on": "2026-12-15",
                           "preferences": "Private preference", "planned_message": "Private unsent draft", "follow_up_priority": "high"}}  # fmt: skip
        assert action(world, core, "commitments.create", made, "add-commitment")[1]["status"] == "done"
        status, found = call(world, core, "GET", "/v1/records/commitments")
        assert status == 200 and found["records"][0]["fields"] == made["fields"]
        assert call(world, core, "GET", "/v1/records/commitments", device=True)[0] == 403
        assert world.sent == []
        assert (
            action(world, core, "commitments.edit", {"id": "occasion", "expected_version": 1, "fields": {"status": "resolved"}}, "mark-commitment")[1]["status"]
            == "done"
        )
    finally:
        world.close()


def test_owner_can_enter_a_health_reading_once_under_separate_consent(tmp_path):
    from datetime import UTC, datetime, timedelta

    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    path = tmp_path / "health-records.db"
    store = RecordStore(path, KEY + "health", frozenset({"health"}))
    world = OpsWorld(tmp_path, records={"health": (StoredRecords(store, "health"), KEY + "hi")})
    core = world.build()
    try:
        when = (world.clock().astimezone(UTC) - timedelta(minutes=1)).isoformat()
        body = {"id": "owner-sample", "measure": "sample mass", "unit": "kg", "value": "65.25", "basis": "measured", "observed_at": when}
        route = "/v1/health/readings"
        assert call(world, core, "POST", route, body, device=True)[0] == 403
        assert call(world, core, "POST", route, body)[0] == 403 and store.in_domain("health") == []
        world.enable(core, "health")
        assert call(world, core, "POST", route, body) == (200, {"id": "owner-sample", "status": "saved"})
        assert call(world, core, "POST", route, body) == (200, {"id": "owner-sample", "status": "already_saved"})
        assert call(world, core, "POST", route, {**body, "value": "66.25"})[0] == 409
        assert call(world, core, "POST", route, {**body, "observed_at": datetime(2026, 12, 31, tzinfo=UTC).isoformat()})[0] == 400
        status, summary = call(world, core, "GET", "/v1/health/summary")
        assert status == 200 and summary["reading_count"] == 1
        assert store.get("owner-sample").record.fields["value"] == "65.25"
        assert b"sample mass" not in path.read_bytes()
    finally:
        world.close()
        store.close()


def test_signed_inventory_preserves_references_when_return_is_recorded(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    fields = {"return_by": "2026-12-15", "warranty_until": "2026-12-16", "receipt_ref": "invoice-721.pdf", "serial_ref": "SER-904"}
    try:
        made = {"id": "device", "title": "Monitor", "date": "2026-12-14", "fields": fields}
        assert action(world, core, "inventory.create", made, "add-owned")[1]["status"] == "done"
        edit = {"id": "device", "expected_version": 1, "fields": {"ownership_status": "returned"}}
        assert action(world, core, "inventory.edit", edit, "record-return")[1]["status"] == "done"
        status, paired = call(world, core, "GET", "/v1/records/inventory", device=True)
        assert status == 200 and paired["records"][0]["fields"] == {
            "return_by": fields["return_by"],
            "warranty_until": fields["warranty_until"],
            "ownership_status": "returned",
        }
        queued = {"op_id": "private-ref-test", "name": "inventory.edit", "payload": {"id": "device", "expected_version": 2, "fields": {"serial_ref": ""}}}
        status, synced = call(world, core, "POST", "/v1/sync", {"ops": [queued]}, device=True)
        assert status == 200 and synced["results"][0]["code"] == "operation_not_allowed"
        _, listed = call(world, core, "GET", "/v1/records/inventory")
        assert listed["records"][0]["version"] == 2
        assert listed["records"][0]["fields"] == {**fields, "ownership_status": "returned"}
    finally:
        world.close()


def test_grocery_list_survives_restart_and_a_purchase_checkmark_is_only_a_local_edit(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        private = "PRIVATE-OAT-MILK-479"
        item = {"id": "grocery-one", "title": private, "date": "2026-12-14", "fields": {"quantity": "2 cartons", "note": "unsweetened", "status": "needed"}}
        assert action(world, core, "groceries.create", item, "new-grocery")[1]["status"] == "done"
        assert call(world, core, "GET", "/v1/records/groceries", device=True)[0] == 403
        checked = {"id": "grocery-one", "expected_version": 1, "fields": {"status": "bought"}}
        assert action(world, core, "groceries.edit", checked, "check-grocery", device=True)[0] == 403
        receipt = action(world, core, "groceries.edit", checked, "check-grocery")[1]
        assert receipt["status"] == "done"
        assert action(world, core, "groceries.edit", checked, "stale-grocery")[1]["code"] == "conflict"
        core.close()
        core = world.build()
        status, listed = call(world, core, "GET", "/v1/records/groceries")
        assert status == 200 and listed["records"][0]["fields"] == {**item["fields"], "status": "bought"}
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": receipt["action_id"]})[1]["status"] == "done"
        assert call(world, core, "GET", "/v1/records/groceries")[1]["records"][0]["fields"] == item["fields"]
        assert world.sent == [] and world.erased == []
        assert private.encode() not in (tmp_path / "core" / "edits.db").read_bytes()
    finally:
        world.close()


def test_signed_approval_reports_the_exact_expiry_and_never_grants_at_the_boundary(tmp_path):
    from datetime import UTC, datetime, timedelta

    world = OpsWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = world.build()
    try:
        draft = {"to": "test@example.invalid", "title": "Synthetic invitation"}
        status, pending = action(world, core, "calendar.send_invitation", draft, "approval-expiry")
        assert status == 200 and pending["status"] == "needs_approval" and pending["exact_payload"] == draft
        deadline = world.clock.now + timedelta(minutes=10)
        assert datetime.fromisoformat(pending["approval_expires_at"]) == deadline
        world.clock.now = deadline
        reply = call(world, core, "POST", "/v1/actions/approve", {"approval_id": pending["approval_id"]})
        assert reply == (200, {"granted": False})
        assert world.sent == []
    finally:
        world.close()


def test_trip_journal_visits_and_attended_events_are_local_versioned_and_undoable(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert action(world, core, "travel.create", TRIP, "journal-trip")[1]["status"] == "done"
        fields = {"journey_status": "visited", "visited_places": "Kyoto\nUji", "attended_events": "Badminton\nAthletics"}
        edit = {"id": TRIP["id"], "expected_version": 1, "fields": fields}
        status, receipt = action(world, core, "travel.edit", edit, "journal-save")
        assert status == 200 and receipt["status"] == "done"
        assert trip(world, core)["fields"] == {**TRIP["fields"], **fields}
        assert action(world, core, "travel.edit", edit, "journal-stale")[1]["code"] == "conflict"
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": receipt["action_id"]})[1]["status"] == "done"
        assert trip(world, core)["fields"] == TRIP["fields"] and world.sent == [] and world.erased == []
        too_long = {"id": TRIP["id"], "expected_version": 3, "fields": {"attended_events": "x" * 1601}}
        assert action(world, core, "travel.edit", too_long, "journal-bound")[1]["status"] != "done"
        assert trip(world, core)["fields"] == TRIP["fields"]
    finally:
        world.close()


def test_inventory_organise_preview_names_the_field_and_undo_changes_only_reviewed_items(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        for record_id, location, title in [("i-a", "Study", "Router"), ("i-b", "Kitchen", "Kettle"), ("i-c", "Attic", "Chair")]:
            payload = {"id": record_id, "title": title, "date": "2026-12-14", "fields": {"location": location}}
            assert action(world, core, "inventory.create", payload, "organise-create-" + record_id)[1]["status"] == "done"
        req = {"domain": "inventory", "kind": "set_field", "field": "location", "value": "Hall", "ids": ["i-a", "i-b"]}
        status, preview = call(world, core, "POST", "/v1/actions/bulk/preview", req)
        assert status == 200 and preview["field"] == "location" and preview["count"] == 2
        assert [(r["title"], r["before"], r["after"]) for r in preview["items"]] == [("Router", "Study", "Hall"), ("Kettle", "Kitchen", "Hall")]

        def locations():
            return {r["id"]: r["fields"]["location"] for r in call(world, core, "GET", "/v1/records/inventory")[1]["records"]}

        assert locations() == {"i-a": "Study", "i-b": "Kitchen", "i-c": "Attic"}
        wire = {key: preview[key] for key in ("preview_id", "set_digest", "count")}
        status, result = call(world, core, "POST", "/v1/actions/bulk/execute", wire)
        assert status == 200 and result["done"] == 2
        assert locations() == {"i-a": "Hall", "i-b": "Hall", "i-c": "Attic"}
        status, undo = call(world, core, "POST", "/v1/actions/bulk/undo", {"bulk_id": result["bulk_id"]})
        assert status == 200 and undo["status"] == "done"
        assert locations() == {"i-a": "Study", "i-b": "Kitchen", "i-c": "Attic"}
    finally:
        world.close()


def test_inventory_repair_is_owner_only_and_recording_a_sale_is_reversible(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    note = "repair-reference-fixture-281"
    try:
        record = {
            "id": "fixture-item",
            "title": "Monitor",
            "date": "2026-12-14",
            "fields": {"ownership_status": "owned", "repair_status": "in_progress", "repair_due": "2026-12-16", "repair_note": note},
        }
        assert action(world, core, "inventory.create", record, "create-repair")[1]["status"] == "done"
        _, paired = call(world, core, "GET", "/v1/records/inventory", device=True)
        assert paired["records"][0]["fields"] == {"ownership_status": "owned"}
        queued = {"op_id": "replace-repair", "name": "inventory.edit", "payload": {"id": "fixture-item", "expected_version": 1, "fields": {"repair_due": ""}}}
        status, synced = call(world, core, "POST", "/v1/sync", {"ops": [queued]}, device=True)
        assert status == 200 and synced["results"][0]["code"] == "operation_not_allowed"
        bad = {"id": "fixture-item", "expected_version": 1, "fields": {"repair_due": "2026-12-32"}}
        assert action(world, core, "inventory.edit", bad, "invalid-repair")[1]["code"] == "bad_date"
        edit = {"id": "fixture-item", "expected_version": 1, "fields": {"ownership_status": "sold", "repair_status": "finished"}}
        _, sold = action(world, core, "inventory.edit", edit, "record-sale")
        assert sold["status"] == "done"
        assert core.close()
        core = world.build()
        _, listed = call(world, core, "GET", "/v1/records/inventory")
        assert listed["records"][0]["fields"] == {**record["fields"], **edit["fields"]}
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": sold["action_id"]})[1]["status"] == "done"
        _, restored = call(world, core, "GET", "/v1/records/inventory")
        assert restored["records"][0]["fields"] == record["fields"]
    finally:
        world.close()


def test_signed_owner_decline_prevents_grant_and_execution_after_restart(tmp_path, caplog):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        # A synthetic recipient and the test outbox only; nothing is sent to any provider.
        invitation = {"to": "declined-owner@example.invalid"}
        status, pending = action(world, core, "calendar.send_invitation", invitation, "decline-example")
        assert status == 200 and pending["status"] == "needs_approval"
        approval = pending["approval_id"]
        path = "/v1/actions/approve"
        decision = {"approval_id": approval, "decision": "decline"}
        assert call(world, core, "POST", path, decision, device=True)[0] == 403
        assert call(world, core, "POST", path, {**decision, "decision": "sometimes"})[0] == 400
        assert call(world, core, "POST", path, decision) == (200, {"granted": False, "declined": True})
        assert core.close()
        core = world.build()
        assert call(world, core, "POST", path, decision) == (200, {"granted": False, "declined": True})
        assert call(world, core, "POST", path, {"approval_id": approval}) == (200, {"granted": False})
        submitted = {"action": "calendar.send_invitation", "payload": invitation, "approval_id": approval, "idempotency_key": "declined-retry-key"}
        status, outcome = call(world, core, "POST", "/v1/actions", submitted)
        assert status == 200 and outcome["status"] == "needs_approval" and outcome["approval_id"] != approval
        assert world.sent == []
        assert "declined-owner@example.invalid" not in caplog.text
    finally:
        world.close()


def test_health_period_is_owner_only_and_filters_inclusive_recorded_days(tmp_path):
    from datetime import UTC, datetime

    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    path = tmp_path / "health-records.db"
    store = RecordStore(path, KEY + "health", frozenset({"health"}))
    world = OpsWorld(tmp_path, records={"health": (StoredRecords(store, "health"), KEY + "hi")})
    world.clock.now = datetime(2026, 12, 14, 18, tzinfo=UTC)
    core = world.build()
    summary = "/v1/health/summary"
    try:
        assert call(world, core, "GET", summary + "?days=7", device=True)[0] == 403
        assert call(world, core, "GET", summary + "?days=7")[1] == {
            "state": "denied",
            "reading_count": 0,
            "measures": [],
            "computed_by_code": True,
        }
        world.enable(core, "health")
        for idx, day in enumerate(("2026-12-07", "2026-12-08", "2026-12-14"), start=1):
            entry = {
                "id": f"sample-period-{idx}",
                "measure": "sample mass",
                "unit": "kg",
                "value": str(60 + idx),
                "basis": "measured",
                "observed_at": day + "T12:00:00+00:00",
            }
            assert call(world, core, "POST", "/v1/health/readings", entry)[0] == 200
        code, result = call(world, core, "GET", summary + "?days=7")
        assert code == 200 and result["period"] == {"from": "2026-12-08", "through": "2026-12-14"}
        assert result["reading_count"] == 2 and result["measures"][0]["minimum"] == "62"
        assert result["measures"][0]["latest"]["date"] == "2026-12-14"
        assert call(world, core, "GET", summary + "?days=30")[1]["reading_count"] == 3
        assert "period" not in call(world, core, "GET", summary)[1]
        assert call(world, core, "GET", summary + "?days=7&days=30")[0] == 400
        assert call(world, core, "GET", summary + "?days=1")[0] == 400
    finally:
        world.close()
        store.close()


def test_private_packing_list_is_versioned_undoable_and_not_shared_to_phone(tmp_path):
    from atlas_core.packing import MAX_PACKING_ITEMS, MAX_PACKING_NAME
    from atlas_core.records import Record, render

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert action(world, core, "travel.create", TRIP, "packing-trip")[1]["status"] == "done"
        private = "PACKING_PRIVATE_TEST_018"
        wire = f"1\t{private}\n0\tAdaptateur"
        patch = {"id": TRIP["id"], "expected_version": 1, "fields": {"packing_checklist": wire}}
        for invalid in ("2\tWrong", "0\ta\tb", "1\t" + "a" * (MAX_PACKING_NAME + 1), "\n".join(["0\ta"] * (MAX_PACKING_ITEMS + 1))):
            bad = {**patch, "fields": {"packing_checklist": invalid}}
            assert action(world, core, "travel.edit", bad, "invalid-packing-" + str(len(invalid)))[1]["status"] != "done"
        assert action(world, core, "travel.edit", patch, "device-packing", device=True)[0] == 403
        queued = {"op_id": "replace-packing", "name": "travel.edit", "payload": patch}
        status, synced = call(world, core, "POST", "/v1/sync", {"ops": [queued]}, device=True)
        assert status == 200 and synced["results"][0]["code"] == "operation_not_allowed"
        _, receipt = action(world, core, "travel.edit", patch, "owner-packing")
        assert receipt["status"] == "done"
        assert private not in render(Record(TRIP["id"], "travel", TRIP["date"], TRIP["title"], patch["fields"] | TRIP["fields"]))
        assert action(world, core, "travel.edit", patch, "stale-packing")[1]["code"] == "conflict"
        assert core.close()
        core = world.build()
        assert trip(world, core)["fields"]["packing_checklist"] == wire
        _, paired = call(world, core, "GET", "/v1/records/travel", device=True)
        assert paired["records"][0]["fields"] == TRIP["fields"]
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": receipt["action_id"]})[1]["status"] == "done"
        assert trip(world, core)["fields"] == TRIP["fields"] and world.sent == [] and world.erased == []
    finally:
        world.close()


def test_private_job_application_stages_change_briefing_without_contacting_employer(tmp_path):
    from datetime import UTC, datetime

    from atlas_core.briefing import upcoming_sections

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        job = {
            "id": "job-test",
            "title": "Design engineer",
            "date": "2026-12-14",
            "fields": {"application_stage": "saved", "employer": "Synthetic employer", "status": "open", "due_on": "2026-12-15"},
        }
        assert action(world, core, "projects.create", {**job, "fields": {**job["fields"], "employer": "  "}}, "job-no-employer")[1]["status"] != "done"
        assert action(world, core, "projects.create", job, "job-create")[1]["status"] == "done"
        assert call(world, core, "GET", "/v1/records/projects", device=True)[0] == 403

        def deadlines():
            assert core.edits is not None
            rows = [(s.record.domain, s.record.record_id, s.record.title, s.record.fields) for s in core.edits.in_domain("projects")]
            return upcoming_sections(rows, datetime(2026, 12, 14, tzinfo=UTC), "daily", UTC)["deadlines"]["items"]

        assert [d["title"] for d in deadlines()] == ["Application follow-up 2026-12-15: Design engineer"]
        bad = {"id": job["id"], "expected_version": 1, "fields": {"application_stage": "closed"}}
        assert action(world, core, "projects.edit", bad, "invalid-state")[1]["status"] != "done"
        close = {**bad, "fields": {"application_stage": "closed", "status": "resolved"}}
        _, receipt = action(world, core, "projects.edit", close, "job-close")
        assert receipt["status"] == "done" and deadlines() == []
        assert action(world, core, "projects.edit", close, "job-stale")[1]["code"] == "conflict"
        assert core.close()
        core = world.build()
        assert deadlines() == []
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": receipt["action_id"]})[1]["status"] == "done"
        assert len(deadlines()) == 1 and world.sent == [] and world.erased == []
    finally:
        world.close()


def test_calendar_and_travel_preserve_each_endpoint_zone_with_exact_instants(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        for domain in ("calendar", "travel"):
            fields = {
                "starts": "2024-10-27T00:30:00Z",
                "starts_zone": "Europe/Amsterdam",
                "ends": "2024-10-27T03:30:00Z",
                "ends_zone": "Asia/Tokyo",
            }
            payload = {"id": f"zones-{domain}", "title": "Synthetic", "date": fields["starts"], "fields": fields}
            assert action(world, core, domain + ".create", payload, "known-zone-" + domain)[1]["status"] == "done"
            _, listed = call(world, core, "GET", "/v1/records/" + domain)
            assert listed["records"][0]["fields"] == fields
            for other in ({"starts_zone": "No/SuchZone"}, {"ends": "", "ends_zone": "Asia/Tokyo"}):
                patch = {"id": payload["id"], "expected_version": 1, "fields": other}
                key = "bad-" + domain + "-".join(other)
                assert action(world, core, domain + ".edit", patch, key)[1]["status"] != "done"
    finally:
        world.close()


def test_remote_undo_is_bound_to_original_connection_across_restart_and_relink(tmp_path):
    from atlas_core.connectors import MemorySecrets

    class Bridge:
        def __init__(self):
            self.state = "off"
            self.calls = 0

        def check(self, credentials):
            assert set(credentials) == {"address", "token"}
            return "ok"

        def act(self, _action, payload, credentials):
            assert set(credentials) == {"address", "token"}
            self.calls += 1
            previous = self.state
            self.state = payload["light"]
            return {"done": True, "previous": {"light": previous}}

    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets())
    core = world.build()
    try:
        fields = {"address": "https://home.example.invalid", "token": "synthetic-token"}
        assert core.connectors is not None
        core.connectors.install("home", bridge)
        assert call(world, core, "POST", "/v1/connectors/home/connect", {"fields": fields})[0] == 200
        _, first = action(world, core, "home.control_device", {"light": "on"}, "first-control")
        assert first["status"] == "done" and bridge.calls == 1
        assert "_undo_link" not in first["result"]
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": first["action_id"]}, device=True)[0] == 403
        assert core.close()
        core = world.build()
        assert core.connectors is not None
        core.connectors.install("home", bridge)
        assert call(world, core, "POST", "/v1/connectors/home/check")[0] == 409  # R8-P1-1: installing an adapter revokes the link; the owner connects again
        assert call(world, core, "POST", "/v1/connectors/home/connect", {"fields": fields})[0] == 200
        assert call(world, core, "POST", "/v1/connectors/home/check")[1]["state"] == "connected"
        route = "/v1/actions/undo"
        # R8-P1-1: the reinstall revoked the original connection, so an undo through it is refused and the device is left as it was
        assert call(world, core, "POST", route, {"action_id": first["action_id"]})[1]["status"] == "refused"
        assert bridge.state == "on" and bridge.calls == 1
        _, second = action(world, core, "home.control_device", {"light": "on"}, "second-control")
        assert second["status"] == "done" and bridge.calls == 2 and bridge.state == "on"
        assert call(world, core, "POST", "/v1/connectors/home/connect", {"fields": fields})[0] == 200  # same address/token still make a new authority
        assert call(world, core, "POST", route, {"action_id": second["action_id"]})[1]["code"] == "undo_conflict"
        _, receipts = call(world, core, "GET", "/v1/actions/receipts")
        assert next(row for row in receipts["receipts"] if row["action_id"] == second["action_id"])["undo"] == "unavailable"
        assert bridge.state == "on" and bridge.calls == 2
    finally:
        world.close()


@pytest.mark.parametrize(("blocking_domain", "expected", "remaining"), [("calendar", "cancelled", 0), ("notes", "completed", 1)])
def test_signed_stop_of_inflight_local_preparation_is_durable_and_late_stop_does_not_undo_completion(
    tmp_path,
    monkeypatch,
    blocking_domain,
    expected,
    remaining,
):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from hashlib import sha256

    route = "/v1/actions/workflow/preparation"
    world = OpsWorld(tmp_path)
    core = world.build()
    entered, release = threading.Event(), threading.Event()
    real = core.edits.create
    draft = {"request_key": "a" * 32, "title": "Synthetic plan", "note": "Synthetic note", "starts": "2026-12-29T10:00:00Z", "ends": "2026-12-29T11:00:00Z"}

    def create(record):
        saved = real(record)
        if record.domain == blocking_domain:
            entered.set()
            assert release.wait(5)
        return saved

    monkeypatch.setattr(core.edits, "create", create)
    try:
        assert call(world, core, "POST", route + "/stop", {"request_key": draft["request_key"]}) == (200, {"status": "not_running"})
        assert call(world, core, "POST", route + "/stop", {"request_key": draft["request_key"]}, device=True)[0] == 403
        with ThreadPoolExecutor(2) as pool:
            saving = pool.submit(call, world, core, "POST", route, draft)
            try:
                assert entered.wait(5)
                stop = pool.submit(call, world, core, "POST", route + "/stop", {"request_key": draft["request_key"]})
                key = sha256(("preparation-" + draft["request_key"]).encode()).hexdigest()
                deadline = time.monotonic() + 5
                while not core.action_gateway.workflow_stop_signalled(key) and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert core.action_gateway.workflow_stop_signalled(key)
            finally:
                release.set()
            assert stop.result(timeout=5) == (200, {"status": "requested"})
            assert saving.result(timeout=5)[1]["status"] == expected
        assert len(core.edits.in_domain("calendar")) == len(core.edits.in_domain("notes")) == remaining
        core.close()
        core = world.build()
        assert call(world, core, "POST", route, draft)[1]["status"] == expected
        assert len(core.edits.in_domain("calendar")) == len(core.edits.in_domain("notes")) == remaining
    finally:
        release.set()
        world.close()


def test_signed_phone_sync_preserves_zone_and_distinguishes_amsterdam_repeated_hour_after_restart(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        cases = (
            ("calendar", "2026-10-25T00:30:00Z", "2026-10-25T01:30:00Z", "Europe/Amsterdam"),
            ("travel", "2026-12-18T20:45:00Z", "2026-12-18T22:15:00Z", "Asia/Kolkata"),
        )
        expected = {}
        for domain, start, end, zone in cases:
            fields = {"starts": start, "ends": end, "starts_zone": zone, "ends_zone": zone}
            payload = {"id": f"regional-{domain}", "date": start, "title": f"Regional fixture {domain}", "fields": fields}
            item = {"op_id": f"region-{domain}", "name": f"{domain}.create", "payload": payload}
            status, response = call(world, core, "POST", "/v1/sync", {"ops": [item]}, device=True)
            assert status == 200 and response["results"][0]["status"] == "applied"
            expected[domain] = fields
        core.close()
        core = world.build()
        for domain, fields in expected.items():
            status, page = call(world, core, "GET", f"/v1/records/{domain}", device=True)
            assert status == 200
            [record] = page["records"]
            assert record["fields"] == fields and record["date"] == fields["starts"]
    finally:
        world.close()
