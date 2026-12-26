"""One broad owner goal delegates only explicitly permitted local lookups and never writes a record."""

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.goal_workflow import category, prepare_goal

PATH = "/v1/goals/preview"


def test_planning_chooses_one_supported_category_or_safe_general_steps():
    assert category("Find a hotel and plan the travel dates") == "travel"
    assert category("Create a deliverable for the project deadline") == "project"
    assert category("Plan a trip to buy something") == "general"


def test_preview_runs_only_selected_sources_and_preserves_phase_outcomes():
    called = []

    def lookup(source):
        called.append(source)
        return {"state": "results" if source == "documents" else "denied", "results": [{}] if source == "documents" else []}

    result = prepare_goal("Plan the holiday", ["documents", "mail"], lookup)
    assert result["category"] == "travel" and len(result["steps"]) == 4
    assert sorted(called) == ["documents", "mail"]
    assert result["sources"] == [
        {"source_type": "documents", "state": "results", "visible_count": 1},
        {"source_type": "mail", "state": "denied", "visible_count": 0},
    ]


def test_goal_route_is_owner_only_and_no_preview_mutates_local_records(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        goal = {"goal": "Plan the invoice project", "source_scope": ["documents", "mail"]}
        assert call("POST", PATH, goal, signed=False, status=401)["code"] == "unauthenticated"
        result = call("POST", PATH, goal)
        assert result["status"] == "partially_completed" and result["category"] == "project"
        assert [phase["state"] for phase in result["sources"]] == ["denied", "denied"]
        world.enable(core, "documents")
        fresh = call("POST", PATH, goal)
        assert fresh["sources"][0]["state"] != "denied" and fresh["sources"][1]["state"] == "denied"
        assert call("POST", PATH, {"goal": goal["goal"], "source_scope": ["finance"]}, status=403)["code"] == "source_denied"
        assert core.edits is not None and core.edits.in_domain("projects") == []
        assert core.tasks.conversations() == [] and world.sent == []
    finally:
        world.close()


def test_specialists_expose_independently_checked_conflicting_exact_amounts_in_the_signed_preview(tmp_path, monkeypatch):
    from test_app import MAIL_MESSAGE

    from atlas_core.mail import InMemoryMailbox

    note = {**MAIL_MESSAGE, "subject": "Atlas invoice AB-317", "body": "Atlas invoice AB-317 total is 219.50 EUR."}
    mailbox = InMemoryMailbox([note])
    world = OpsWorld(tmp_path, mailbox=("mail", mailbox))
    try:
        doc = world.docs / "atlas-invoice-conflict.txt"
        doc.write_text("Atlas invoice AB-317 total is 219.05 EUR.", encoding="utf-8")
        core = world.build()
        world.enable(core, "documents", "mail")
        for name in ("documents", "mail"):
            core.indexes[name].scan()
            core.indexes[name].run(100)
        call = _api(world, core)
        goal = {"goal": "Plan payment of Atlas invoice AB-317 total", "source_scope": ["documents", "mail"]}
        planned = call("POST", PATH, goal)
        compared = planned["conflicts"]
        assert planned["comparison_state"] == "checked"
        assert {ref["source_type"] for ref in planned["source_refs"]} == {"documents", "mail"}
        excerpts = {row["source_type"]: row["excerpt"] for row in planned["source_refs"]}
        assert "219.05 EUR" in excerpts["documents"] and "219.50 EUR" in excerpts["mail"]
        assert all(0 < len(value) <= 400 for value in excerpts.values())
        assert planned["specialist_checks"] == {"planned": 2, "ran": 2, "checked": 2}
        assert len(compared) == 1 and compared[0]["authority"] == "not_established"
        assert compared[0]["currency"] == "EUR"
        assert [(r["source_type"], r["exact_value"]) for r in compared[0]["figures"]] == [("documents", "219.05"), ("mail", "219.50")]
        assert all(r["exact_value"] in r["excerpt"] for r in compared[0]["figures"])
        assert core.tasks.conversations() == [] and world.sent == []

        conflict_read = core.service._goal_source

        revoked = False

        def revoke(permit, ref):
            nonlocal revoked
            snapshot = conflict_read(permit, ref)
            if ref["source_type"] == "mail" and not revoked:
                revoked = True
                core.designation.withdraw("mail", "goal-conflict-access-lost")
            return snapshot

        monkeypatch.setattr(core.service, "_goal_source", revoke)
        withdrawn = call("POST", PATH, goal, status=403)
        assert withdrawn["code"] == "source_denied" and "source_refs" not in withdrawn and "conflicts" not in withdrawn
        assert "219.50 EUR" not in repr(withdrawn) and "219.05 EUR" not in repr(withdrawn)
    finally:
        world.close()


def test_specialist_comparison_does_not_invent_an_exchange_rate_or_equate_distinct_records(tmp_path):
    from conftest import passage

    from atlas_core.evidence import StoredSource
    from atlas_core.goal_workflow import compare_findings

    first = StoredSource("doc-example-1", "documents", "Atlas invoice AB-317 total is 219.05 EUR.")
    for words in ("Atlas invoice AB-318 total is 219.50 EUR.", "Atlas invoice AB-317 total is 219.50 USD.", "Atlas invoice total is 219.50 EUR."):
        second = StoredSource("mail-example-1", "mail", words)
        refs = [passage(item, 0, len(item.text))["evidence"] for item in (first, second)]
        sources = {item.source_id: item for item in (first, second)}
        assert compare_findings(refs, lambda ref, sources=sources: sources.get(ref["source_id"])) == ([], False)


def test_specialists_surface_conflicting_civil_dates_but_never_guess_from_an_invalid_date():
    from conftest import passage

    from atlas_core.evidence import StoredSource
    from atlas_core.goal_workflow import compare_findings

    first = StoredSource("doc-example-1", "documents", "Atlas invoice AB-317 due date is 2027-02-28.")
    second = StoredSource("mail-example-1", "mail", "Atlas invoice AB-317 payment due: 2027-03-02.")
    sources = {item.source_id: item for item in (first, second)}
    refs = [passage(item, 0, len(item.text))["evidence"] for item in (first, second)]
    found, clipped = compare_findings(refs, lambda ref: sources.get(ref["source_id"]))
    assert not clipped
    assert found[0]["field"] == "due_date"
    assert [value["exact_value"] for value in found[0]["figures"]] == ["2027-02-28", "2027-03-02"]
    corrupted = StoredSource("mail-example-1", "mail", "Atlas invoice AB-317 payment due: 2027-02-30.")
    sources[corrupted.source_id] = corrupted
    refs[1] = passage(corrupted, 0, len(corrupted.text))["evidence"]
    assert compare_findings(refs, lambda ref, sources=sources: sources.get(ref["source_id"])) == ([], False)


def test_goal_workflow_refuses_wrong_scope_or_unreconciled_results_instead_of_showing_counts():
    value = {"state": "results", "results": [{}], "goal_refs": [{"source_type": "mail", "source_id": "test-item"}]}
    result = prepare_goal("Plan the holiday", ["documents"], lambda _: value, source_check=lambda _: True)
    assert result["status"] == "partially_completed"
    assert result["sources"] == [{"source_type": "documents", "state": "failed", "visible_count": 0}]
    no_refs = value | {"goal_refs": []}
    denied = prepare_goal("Plan the holiday", ["documents"], lambda _: no_refs, source_check=lambda _: True)
    assert denied["sources"][0]["visible_count"] == 0 and not denied["_goal_refs"]


def test_goal_signed_response_distinguishes_no_specialists_from_checked_outputs(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        no_sources = call("POST", PATH, {"goal": "Plan a project", "source_scope": []})
        assert no_sources["specialist_checks"] == {"planned": 0, "ran": 0, "checked": 0}
        covered = call("POST", PATH, {"goal": "Plan a project", "source_scope": ["documents"]})
        assert covered["specialist_checks"] == {"planned": 1, "ran": 1, "checked": 1}
        assert covered["sources"][0]["state"] == "denied"
    finally:
        world.close()


def test_goal_verifier_runs_after_selected_readers_and_checks_its_own_output(monkeypatch):
    from conftest import passage

    from atlas_core import goal_workflow
    from atlas_core.evidence import StoredSource

    doc = StoredSource("doc-example-1", "documents", "Atlas invoice AB-317 total is 219.05 EUR.")
    mail = StoredSource("mail-example-1", "mail", "Atlas invoice AB-317 total is 219.50 EUR.")
    sources = {"documents": doc, "mail": mail}
    read = set()

    def lookup(source):
        read.add(source)
        item = sources[source]
        return {"state": "results", "results": [{}], "goal_refs": [passage(item, 0, len(item.text))["evidence"]]}

    def resolve(ref):
        return sources[ref["source_type"]]

    verifier = goal_workflow._compare_sources

    def corrupt(context, resolve_evidence):
        assert read == {"documents", "mail"}
        assert set(context.inputs) == read and context.contract.tools == frozenset()
        compared = verifier(context, resolve_evidence)
        return compared | {"conflicts": []}  # a missing conflict is not accepted as a successful verification

    monkeypatch.setattr(goal_workflow, "_compare_sources", corrupt)
    rejected = prepare_goal("Compare invoice AB-317", ["documents", "mail"], lookup, source_check=lambda ref: resolve(ref) is not None, read_evidence=resolve)
    assert rejected["status"] == "partially_completed" and rejected["comparison_state"] == "unavailable"
    assert "conflicts" not in rejected and len(rejected["_goal_refs"]) == 2


def test_goal_verifier_cannot_replace_the_supervisor_copy_of_its_dependencies(monkeypatch):
    from conftest import passage

    from atlas_core import goal_workflow
    from atlas_core.evidence import StoredSource

    doc = StoredSource("doc-example-1", "documents", "Atlas invoice AB-317 total is 219.05 EUR.")
    mail = StoredSource("mail-example-1", "mail", "Atlas invoice AB-317 total is 219.50 EUR.")
    sources = {"documents": doc, "mail": mail}

    def lookup(source):
        item = sources[source]
        return {"state": "results", "results": [{}], "goal_refs": [passage(item, 0, len(item.text))["evidence"]]}

    def replace_dependency_copy(ctx, _resolve):
        ctx.inputs["mail"]["refs"].clear()
        return {"comparison_state": "not_enough_evidence", "refs": ctx.inputs["documents"]["refs"], "conflicts": [], "incomplete": False}

    monkeypatch.setattr(goal_workflow, "_compare_sources", replace_dependency_copy)
    result = prepare_goal(
        "Compare invoice AB-317", ["documents", "mail"], lookup, source_check=lambda ref: True, read_evidence=lambda ref: sources[ref["source_type"]]
    )
    assert result["comparison_state"] == "unavailable" and "conflicts" not in result
    assert {ref["source_type"] for ref in result["_goal_refs"]} == {"documents", "mail"}


def test_bounded_conflict_report_is_not_marked_fully_checked(monkeypatch):
    from conftest import passage

    from atlas_core import goal_workflow
    from atlas_core.evidence import StoredSource

    first = StoredSource("doc-example-1", "documents", "Atlas invoice AB-317 total is 219.05 EUR. Atlas invoice AB-317 due date is 2027-02-28.")
    second = StoredSource("mail-example-1", "mail", "Atlas invoice AB-317 total is 219.50 EUR. Atlas invoice AB-317 due date is 2027-03-02.")
    refs = [passage(item, 0, len(item.text))["evidence"] for item in (first, second)]
    sources = {item.source_id: item for item in (first, second)}

    def lookup(ref):
        return sources.get(ref["source_id"])

    full = goal_workflow._comparison(refs, lookup, incomplete=False)
    assert full["comparison_state"] == "checked" and len(full["conflicts"]) == 2
    monkeypatch.setattr(goal_workflow, "_CONFLICT_DISPLAY_LIMIT", 1)
    bounded = goal_workflow._comparison(refs, lookup, incomplete=False)
    assert bounded["comparison_state"] == "partial" and bounded["incomplete"]
    assert bounded["conflicts"] == full["conflicts"][:1]


def test_selected_trip_file_and_calendar_run_read_only_without_granting_a_documents_index(tmp_path):
    import hashlib
    import json

    import pytest
    from test_domains import CALENDAR, DomainWorld

    from atlas_core.api import Request
    from atlas_core.identity import sign_request
    from atlas_core.records import InMemoryRecords, Record
    from atlas_core.relay import RelayRefused, _declared

    world = DomainWorld(tmp_path)
    flight = Record("flight1", "calendar", "2027-02-28T00:00:00+00:00", "Booking AB-317 departure date: 2027-02-28.", {"starts": "2027-02-28T09:00:00+00:00"})
    world.sources["calendar"] = InMemoryRecords("calendar", [*CALENDAR, flight])
    try:
        core = world.build()
        call = _api(world, core)
        document = "Private train itinerary. Plan around the dentist appointment."
        goal = {
            "goal": "Plan trip near Dentist appointment",
            "source_scope": ["calendar"],
            "document_text": document,
            "document_sha256": hashlib.sha256(document.encode()).hexdigest(),
        }
        assert call("POST", PATH, goal, status=403)["code"] == "source_denied"
        world.enable(core, "calendar")
        core.indexes["calendar"].scan()
        while core.indexes["calendar"].run(20)["pending"]:
            pass
        assert call("POST", PATH, goal | {"source_scope": ["finance"]}, status=400)["code"] == "invalid_request"
        assert call("POST", PATH, goal | {"document_sha256": "a" * 64}, status=400)["code"] == "invalid_request"
        with pytest.raises(RelayRefused, match="path_not_forwarded"):
            _declared(b"POST /v1/goals/preview HTTP/1.1\r\nHost: phone\r\nContent-Length: 2")
        body = json.dumps(goal).encode()
        headers = sign_request(world.key, "client-mac-0001", "POST", PATH, body, world.clock(), version="1.1")
        response = core.api.handle(Request("POST", PATH, headers, body))
        assert response.status == 200 and response.delivery_guard is not None, response.body
        result = json.loads(response.for_delivery().body)
        assert result["category"] == "travel" and result["steps"]
        refs = {item["source_type"]: item["excerpt"] for item in result["source_refs"]}
        assert refs["documents"] == document and "Dentist appointment" in refs["calendar"]
        assert core.access.grant_id("documents") is None
        assert not core.tasks.ids_in(("queued", "running", "completed"))
        itinerary = "Booking AB-317 departure date: 2027-02-27."
        dated = call(
            "POST",
            PATH,
            {
                "goal": "Plan trip booking AB-317 departure date",
                "source_scope": ["calendar"],
                "document_text": itinerary,
                "document_sha256": hashlib.sha256(itinerary.encode()).hexdigest(),
            },
        )
        assert any(item["field"] == "departure_date" for item in dated.get("conflicts", [])), dated
        old_body = json.dumps({"goal": "Dentist appointment", "source_scope": ["calendar"]}).encode()
        old_signed = sign_request(world.key, "client-mac-0001", "POST", PATH, old_body, world.clock(), version="1.1")
        indexed_only = core.api.handle(Request("POST", PATH, old_signed, old_body))
        assert indexed_only.status == 200 and b"Dentist" in indexed_only.for_delivery().body
        world.enable(core, "finance")
        core.indexes["finance"].scan()
        while core.indexes["finance"].run(20)["pending"]:
            pass
        expense_goal = goal | {"goal": "Plan trip Dentist appointment and rent payment 412.30 EUR", "source_scope": ["calendar", "finance"]}
        assert call("POST", PATH, expense_goal, status=400)["code"] == "invalid_request"
        assert call("POST", PATH, expense_goal | {"finance_grant_id": "stale_grant"}, status=403)["code"] == "source_denied"
        photo = "Photo of the printed itinerary: Booking AB-317 departure date: 2027-02-27."
        assert call("POST", PATH, expense_goal | {"photo_text": photo}, status=400)["code"] == "invalid_request"
        approved = expense_goal | {
            "finance_grant_id": core.access.grant_id("finance"),
            "photo_text": photo,
            "photo_sha256": hashlib.sha256(photo.encode()).hexdigest(),
        }
        packed = json.dumps(approved).encode()
        signed_approved = sign_request(world.key, "client-mac-0001", "POST", PATH, packed, world.clock(), version="1.1")
        receipt = core.api.handle(Request("POST", PATH, signed_approved, packed))
        assert receipt.status == 200 and receipt.delivery_guard is not None, receipt.body
        expenses = json.loads(receipt.for_delivery().body)
        assert any(item["source_type"] == "finance" and "412.30" in item.get("excerpt", "") for item in expenses["source_refs"]), json.dumps(expenses)
        assert {"documents", "calendar", "finance", "photos"} == {item["source_type"] for item in expenses["source_refs"]}
        assert next(item["excerpt"] for item in expenses["source_refs"] if item["source_type"] == "photos") == photo
        assert core.access.grant_id("photos") is None
        core.designation.withdraw("finance", "fixture-finance-withdrawal")
        after_expense = receipt.for_delivery()
        assert after_expense.status == 403 and b"412.30" not in after_expense.body and b"printed itinerary" not in after_expense.body
        core.designation.withdraw("calendar", "fixture-withdrawal")
        after = response.for_delivery()
        assert after.status == 403 and b"Private train" not in after.body and b"Dentist" not in after.body
        old_revoked = indexed_only.for_delivery()
        assert old_revoked.status == 403 and b"Dentist" not in old_revoked.body
    finally:
        world.close()


def test_trip_date_disagreement_compares_same_booking_and_date_role_only():
    from conftest import passage

    from atlas_core.evidence import StoredSource
    from atlas_core.goal_workflow import compare_findings

    document = StoredSource("trip-file-1", "documents", "Booking AB-317 departure date: 2027-02-27.")
    for words, expected in (
        ("Booking AB-317 departure date: 2027-02-28.", ["2027-02-27", "2027-02-28"]),
        ("Reservation AB-317 arrival date: 2027-02-28.", []),
        ("Booking AB-318 departure date: 2027-02-28.", []),
        ("Booking AB-317 departure date: 2027-02-30.", []),
        ("Booking AB-317 departure date: 2027-02-28T15:00:00+05:30.", []),
        ("Departure date: 2027-02-28.", []),
    ):
        event = StoredSource("trip-calendar-1", "calendar", words)
        refs = [passage(item, 0, len(item.text))["evidence"] for item in (document, event)]
        sources = {item.source_id: item for item in (document, event)}
        found, clipped = compare_findings(refs, lambda ref, current=sources: current.get(ref["source_id"]))
        assert not clipped
        if expected:
            assert len(found) == 1 and found[0]["field"] == "departure_date"
            assert found[0]["authority"] == "not_established"
            assert [figure["exact_value"] for figure in found[0]["figures"]] == expected
        else:
            assert found == []


def test_trip_file_evidence_never_cuts_a_date_or_offset_mid_line():
    from atlas_core.evidence import StoredSource, resolve_stored
    from atlas_core.goal_workflow import reviewed_line_refs

    unsafe_line = "z" * 357 + " Booking AB-317 departure date: 2027-02-28T15:00:00+05:30"
    later = "Booking AB-317 arrival date: 2027-03-01."
    document = StoredSource("goal-file-1", "documents", unsafe_line + "\r\n" + later)
    refs, partial = reviewed_line_refs(document, 400)
    assert partial and len(refs) == 1
    assert resolve_stored(refs[0], document) == later


def test_a_goal_too_vague_to_plan_asks_one_essential_question_and_reads_no_source(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        world.enable(core, "documents")
        for vague in ("help", "it", "a b c 1 2"):
            asked = call("POST", PATH, {"goal": vague, "source_scope": ["documents"]})
            assert asked == {"category": "general", "status": "needs_clarification", "clarification": "outcome_needed", "steps": [], "sources": []}
        planned = call("POST", PATH, {"goal": "Plan the invoice project", "source_scope": ["documents"]})
        assert planned["status"] != "needs_clarification" and planned["sources"]
    finally:
        world.close()


def _agent_steps():
    return {
        "accepted": True,
        "steps": [
            {"tool": "search", "source": "documents", "query": "rent", "state": "planned"},
            {"tool": "notes.create", "payload": {"id": "n1", "title": "Pay rent"}, "state": "planned"},
            {"tool": "calendar.create", "payload": {"id": "c1", "title": "Visit"}, "state": "planned"},
        ],
    }


def test_owner_pause_stops_before_the_next_step_and_resume_runs_each_step_once():
    from atlas_core.goal_workflow import run_agent_steps

    agent, searched, acted, saves = _agent_steps(), [], [], []
    pause_requested = {"on": False}

    def act(index, tool, payload):
        acted.append(tool)
        pause_requested["on"] = True  # the owner pauses while the first action is running
        return {"status": "done", "action_id": f"a{index}"}

    outcome = run_agent_steps(
        agent,
        search=lambda source, query: searched.append(source),
        act=act,
        boundary=lambda: None,
        save=lambda: saves.append(1),
        paused=lambda: pause_requested["on"],
    )
    assert outcome == "paused"
    assert [s["state"] for s in agent["steps"]] == ["done", "done", "planned"]
    assert acted == ["notes.create"] and searched == ["documents"]

    pause_requested["on"] = False
    assert run_agent_steps(agent, search=lambda s, q: searched.append(s), act=act, boundary=lambda: None, save=lambda: None) == "finished"
    assert [s["state"] for s in agent["steps"]] == ["done", "done", "done"]
    assert acted == ["notes.create", "calendar.create"] and searched == ["documents"]


def test_a_pause_requested_before_start_runs_nothing_and_keeps_every_step_planned():
    from atlas_core.goal_workflow import run_agent_steps

    agent = _agent_steps()
    searched, acted = [], []
    outcome = run_agent_steps(
        agent,
        search=lambda source, query: searched.append(source),
        act=lambda index, tool, payload: acted.append(tool) or {"status": "done"},
        boundary=lambda: None,
        save=lambda: None,
        paused=lambda: True,
    )
    assert outcome == "paused"
    assert [s["state"] for s in agent["steps"]] == ["planned", "planned", "planned"]
    assert searched == [] and acted == []
