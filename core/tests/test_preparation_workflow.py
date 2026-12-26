"""Owner-signed, private calendar and note recipe through the real API handler."""

from test_operations_api import OpsWorld
from test_trip_preparation import call

PATH = "/v1/actions/workflow/preparation"
PLAN = {
    "request_key": "0123456789abcdef0123456789abcdef",
    "title": "Prepare equipment",
    "note": "Bring the local equipment checklist.",
    "starts": "2026-12-18T10:00:00+01:00",
    "ends": "2026-12-18T11:00:00+01:00",
}


def test_owner_runs_preparation_recipe_once_and_phone_cannot_run_it(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert call(world, core, "POST", PATH, PLAN, device=True)[0] == 403
        first = call(world, core, "POST", PATH, PLAN)
        assert first == (
            200,
            {"status": "completed", "code": "", "confirmed": ["calendar.create", "notes.create"], "reversed": [], "unreversed": [], "uncertain": []},
        )
        assert core.close()
        core = world.build()
        assert call(world, core, "POST", PATH, PLAN) == first
        assert call(world, core, "POST", PATH, {**PLAN, "title": "Changed"})[1]["code"] == "workflow_plan_changed"
        entries = call(world, core, "GET", "/v1/records/calendar")[1]["records"]
        notes = call(world, core, "GET", "/v1/records/notes")[1]["records"]
        assert len(entries) == len(notes) == 1 and entries[0]["title"] == notes[0]["title"] == PLAN["title"]
        assert notes[0]["fields"]["text"] == PLAN["note"]
        assert world.sent == [] and world.erased == []
    finally:
        world.close()


def test_invalid_preparation_does_not_save_records_or_accept_arbitrary_actions(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert call(world, core, "POST", PATH, {**PLAN, "action": "calendar.send_invitation"})[0] == 400
        invalid = call(world, core, "POST", PATH, {**PLAN, "ends": "2026-12-18T09:00:00+01:00"})
        assert invalid[1]["status"] != "completed"
        assert call(world, core, "GET", "/v1/records/calendar")[1]["records"] == []
        assert call(world, core, "GET", "/v1/records/notes")[1]["records"] == []
        assert world.sent == []
    finally:
        world.close()


def test_preparation_rolls_back_calendar_if_the_note_cannot_be_created(tmp_path):
    from hashlib import sha256

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        token = sha256(("preparation-" + PLAN["request_key"]).encode()).hexdigest()[:24]
        existing = {"id": "note-" + token, "date": PLAN["starts"], "title": "Existing", "fields": {"text": "Keep this."}}
        status, reply = call(
            world,
            core,
            "POST",
            "/v1/actions",
            {
                "action": "notes.create",
                "idempotency_key": "fixture-existing-note",
                "payload": existing,
            },
        )
        assert status == 200 and reply["status"] == "done"
        status, result = call(world, core, "POST", PATH, PLAN)
        assert status == 200 and result["status"] == "failed_rolled_back"
        assert result["confirmed"] == result["reversed"] == ["calendar.create"]
        assert result["uncertain"] == result["unreversed"] == []
        assert call(world, core, "GET", "/v1/records/calendar")[1]["records"] == []
        notes = call(world, core, "GET", "/v1/records/notes")[1]["records"]
        assert len(notes) == 1 and notes[0]["fields"]["text"] == "Keep this."
        assert world.sent == []
    finally:
        world.close()


def test_preparation_receipts_survive_restart_and_can_undo_only_each_confirmed_step(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert call(world, core, "POST", PATH, PLAN)[1]["status"] == "completed"
        assert core.close()
        core = world.build()
        status, result = call(world, core, "GET", "/v1/actions/receipts")
        assert status == 200
        receipts = {row["action"]: row for row in result["receipts"]}
        assert set(receipts) == {"calendar.create", "notes.create"}
        note = receipts["notes.create"]
        calendar = receipts["calendar.create"]
        assert note["undo"] == calendar["undo"] == "available"
        assert note["idempotency_key"].endswith(":1") and calendar["idempotency_key"].endswith(":0")
        assert PLAN["note"] not in repr(result) and PLAN["title"] not in repr(result)
        direct = {
            "action": "notes.create",
            "idempotency_key": note["idempotency_key"],
            "payload": {
                "id": "detached-note",
                "date": PLAN["starts"],
                "title": "Standalone note",
                "fields": {"text": "Standalone note"},
            },
        }
        assert call(world, core, "POST", "/v1/actions", direct)[0] == 400
        undo = {"action_id": note["action_id"]}
        assert call(world, core, "POST", "/v1/actions/undo", undo, device=True)[0] == 403
        assert call(world, core, "POST", "/v1/actions/undo", undo)[1]["code"] == "undone"
        assert not call(world, core, "GET", "/v1/records/notes")[1]["records"]
        assert len(call(world, core, "GET", "/v1/records/calendar")[1]["records"]) == 1
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": calendar["action_id"]})[1]["code"] == "undone"
        assert not call(world, core, "GET", "/v1/records/calendar")[1]["records"]
        assert not world.sent
    finally:
        world.close()


def test_preparation_receipt_cannot_erase_an_edited_note(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert call(world, core, "POST", PATH, PLAN)[1]["status"] == "completed"
        notes = call(world, core, "GET", "/v1/records/notes")[1]["records"]
        receipt = next(row for row in call(world, core, "GET", "/v1/actions/receipts")[1]["receipts"] if row["action"] == "notes.create")
        saved = call(
            world,
            core,
            "POST",
            "/v1/actions",
            {
                "action": "notes.edit",
                "idempotency_key": "edit-the-preparation-note",
                "payload": {"id": notes[0]["id"], "expected_version": 1, "fields": {"text": "Preserve the updated text."}},
            },
        )
        assert saved[1]["status"] == "done"
        undo = call(world, core, "POST", "/v1/actions/undo", {"action_id": receipt["action_id"]})
        assert undo[1]["status"] == "refused" and undo[1]["code"] == "undo_conflict"
        assert call(world, core, "GET", "/v1/records/notes")[1]["records"][0]["fields"]["text"] == "Preserve the updated text."
        assert len(call(world, core, "GET", "/v1/records/calendar")[1]["records"]) == 1
    finally:
        world.close()


def test_optional_private_follow_up_is_exact_replay_safe_and_absent_without_selection(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        exact = {**PLAN, "follow_up_on": "2026-12-20"}
        status, report = call(world, core, "POST", PATH, exact)
        assert status == 200 and report["status"] == "completed"
        assert report["confirmed"] == ["calendar.create", "notes.create", "commitments.create"]
        assert call(world, core, "POST", PATH, exact) == (status, report)
        assert call(world, core, "POST", PATH, {**exact, "follow_up_on": "2026-12-21"})[1]["code"] == "workflow_plan_changed"
        own = call(world, core, "GET", "/v1/records/commitments")[1]["records"]
        assert len(own) == 1 and own[0]["fields"] == {"person": "Me", "due_on": "2026-12-20", "status": "open"}
        invalid = {**PLAN, "request_key": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "follow_up_on": "2027-02-30"}
        assert call(world, core, "POST", PATH, invalid)[0] == 400
        assert len(call(world, core, "GET", "/v1/records/calendar")[1]["records"]) == 1
        assert world.sent == []
    finally:
        world.close()


def test_failure_of_the_follow_up_reverses_the_event_and_note(tmp_path):
    from hashlib import sha256

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        token = sha256(("preparation-" + PLAN["request_key"]).encode()).hexdigest()[:24]
        existing = {"id": "commitment-" + token, "date": "2026-12-20", "title": "Existing", "fields": {"person": "Me", "status": "open"}}
        status, created = call(
            world, core, "POST", "/v1/actions", {"action": "commitments.create", "idempotency_key": "fixture-existing-commitment", "payload": existing}
        )
        assert status == 200 and created["status"] == "done"
        _, outcome = call(world, core, "POST", PATH, {**PLAN, "follow_up_on": "2026-12-20"})
        assert outcome["status"] == "failed_rolled_back"
        assert outcome["reversed"] == ["notes.create", "calendar.create"]
        assert call(world, core, "GET", "/v1/records/calendar")[1]["records"] == []
        assert call(world, core, "GET", "/v1/records/notes")[1]["records"] == []
        items = call(world, core, "GET", "/v1/records/commitments")[1]["records"]
        assert len(items) == 1 and items[0]["title"] == "Existing"
    finally:
        world.close()


def test_partial_preparation_response_distinguishes_the_record_that_could_not_be_reversed(tmp_path, monkeypatch):
    from hashlib import sha256

    from atlas_core.actions import Outcome

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        token = sha256(("preparation-" + PLAN["request_key"]).encode()).hexdigest()[:24]
        payload = {"id": "commitment-" + token, "date": "2026-12-20", "title": "Existing", "fields": {"person": "Me", "status": "open"}}
        assert (
            call(world, core, "POST", "/v1/actions", {"action": "commitments.create", "idempotency_key": "fixture-existing-commitment", "payload": payload})[1][
                "status"
            ]
            == "done"
        )
        gateway = core.action_gateway
        assert gateway is not None
        undo = gateway.undo
        attempted = []

        def sometimes_fails(action_id, *, owner_active=lambda: True):
            attempted.append(action_id)
            return Outcome("failed", code="outcome_unknown") if len(attempted) == 1 else undo(action_id, owner_active=owner_active)

        monkeypatch.setattr(gateway, "undo", sometimes_fails)
        exact = {**PLAN, "follow_up_on": "2026-12-20"}
        status, report = call(world, core, "POST", PATH, exact)
        assert status == 200 and report["status"] == "failed_partial"
        assert report["confirmed"] == ["calendar.create", "notes.create"]
        assert report["reversed"] == ["calendar.create"]
        assert report["unreversed"] == ["notes.create"] and report["uncertain"] == []
        assert call(world, core, "GET", "/v1/records/calendar")[1]["records"] == []
        assert len(call(world, core, "GET", "/v1/records/notes")[1]["records"]) == 1
        assert world.sent == []
    finally:
        world.close()


def test_replaying_after_undoing_only_the_follow_up_never_undoes_the_other_records(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        exact = {**PLAN, "follow_up_on": "2026-12-20"}
        assert call(world, core, "POST", PATH, exact)[1]["status"] == "completed"
        receipt = next(row for row in call(world, core, "GET", "/v1/actions/receipts")[1]["receipts"] if row["action"] == "commitments.create")
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": receipt["action_id"]})[1]["code"] == "undone"
        assert core.close()
        core = world.build()
        status, report = call(world, core, "POST", PATH, exact)
        assert status == 200 and report["status"] == "refused" and report["code"] == "workflow_step_undone"
        assert report["confirmed"] == report["reversed"] == report["unreversed"] == report["uncertain"] == []
        assert len(call(world, core, "GET", "/v1/records/calendar")[1]["records"]) == 1
        assert len(call(world, core, "GET", "/v1/records/notes")[1]["records"]) == 1
        assert call(world, core, "GET", "/v1/records/commitments")[1]["records"] == []
    finally:
        world.close()


def test_private_trip_recipe_is_signed_plan_bound_and_never_touches_calendar(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        trip = {**PLAN, "title": "Synthetic trip", "recipe": "trip", "follow_up_on": "2026-12-19"}
        assert call(world, core, "POST", PATH, trip, device=True)[0] == 403
        assert call(world, core, "POST", PATH, {**trip, "recipe": "book_a_flight"})[0] == 400
        status, saved = call(world, core, "POST", PATH, trip)
        assert status == 200 and saved["confirmed"] == ["travel.create", "notes.create", "commitments.create"]
        assert call(world, core, "GET", "/v1/records/calendar")[1]["records"] == []
        trips = call(world, core, "GET", "/v1/records/travel")[1]["records"]
        assert len(trips) == 1 and trips[0]["fields"]["journey_status"] == "planned"
        assert trips[0]["fields"]["starts"] == trip["starts"] and "booking" not in trips[0]["fields"]
        assert core.close()
        core = world.build()
        assert call(world, core, "POST", PATH, trip) == (200, saved)
        assert call(world, core, "POST", PATH, {**trip, "recipe": "event"})[1]["code"] == "workflow_plan_changed"
        assert world.sent == [] and world.erased == []
    finally:
        world.close()


def test_interrupted_owner_preparation_keeps_only_already_committed_local_steps(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        write = core.edits.create

        def close_after_calendar(*args, **kwargs):
            result = write(*args, **kwargs)
            if args[0].domain == "calendar":
                core.api.begin_shutdown()
            return result

        monkeypatch.setattr(core.edits, "create", close_after_calendar)
        status, result = call(world, core, "POST", PATH, PLAN)
        assert status == 403 and result["code"] == "forbidden"
        assert len(core.edits.in_domain("calendar")) == 1 and not core.edits.in_domain("notes") and not world.sent
        assert core.close()
        core = world.build()
        assert call(world, core, "POST", PATH, PLAN)[1]["status"] == "completed"
        assert len(core.edits.in_domain("calendar")) == len(core.edits.in_domain("notes")) == 1 and not world.sent
    finally:
        world.close()
