from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core import operations
from atlas_core.records import Record


def test_owner_can_page_every_local_record_and_a_changed_snapshot_never_mixes_results(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "RECORD_PAGE_SIZE", 2)
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        assert core.edits is not None
        for i in range(4):
            core.edits.create(Record(f"record-{i}", "projects", f"2026-12-0{i + 1}", f"Project {i}", {"status": "open"}))
        caller = _api(world, core)
        endpoint = "/v1/records/projects"
        first = caller("GET", endpoint)
        assert first["offset"] == 0 and first["total"] == 4 and first["previous_cursor"] is None
        assert [row["id"] for row in first["records"]] == ["record-3", "record-2"]
        second = caller("GET", endpoint + "?cursor=" + first["next_cursor"])
        assert second["offset"] == 2 and second["total"] == 4 and second["next_cursor"] is None
        assert [row["id"] for row in second["records"]] == ["record-1", "record-0"]
        assert caller("GET", endpoint + "?cursor=" + second["previous_cursor"]) == first
        core.edits.update("record-1", 1, title="Updated")
        stale = caller("GET", endpoint + "?cursor=" + first["next_cursor"], status=409)
        assert "records" not in stale
        fresh = caller("GET", endpoint)
        assert fresh["next_cursor"] != first["next_cursor"]  # even though the count didn't change
        assert len(caller("GET", endpoint + "?cursor=" + fresh["next_cursor"])["records"]) == 2
    finally:
        world.close()


def test_library_discloses_rank_shortlisting_separately_from_index_completion(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        for i in range(24):  # more files than the Library shows (LIBRARY_LIMIT, 20)
            (world.docs / f"maple-{i}.txt").write_text(f"Maple specific worksheet row variant {i}.", encoding="utf-8")
        core = world.build()
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        index.run(100)
        report = _api(world, core)("POST", "/v1/library/search", {"query": "Maple specific worksheet", "scope": ["documents"]})
        assert report["coverage"][0]["complete"] is True
        assert report["ranked_shortlist"] is True and len(report["results"]) == 20
    finally:
        world.close()


def test_previous_core_cursor_cannot_page_a_reopened_store_even_with_identical_row_counts_and_history(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "RECORD_PAGE_SIZE", 2)
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        assert core.edits is not None
        for i in range(3):
            core.edits.create(Record(f"row-{i}", "projects", f"2026-12-0{i + 1}", f"Project {i}", {"status": "open"}))
        path = "/v1/records/projects"
        before = _api(world, core)("GET", path)
        assert before["total"] == 3 and before["next_cursor"]
        assert core.close()
        core = world.build()
        signed = _api(world, core)
        stale = signed("GET", path + "?cursor=" + before["next_cursor"], status=409)
        assert "records" not in stale and stale["code"] == "conflict"
        current = signed("GET", path)
        assert current["next_cursor"] != before["next_cursor"]
        assert current["records"] == before["records"] and current["total"] == before["total"]
        assert len(signed("GET", path + "?cursor=" + current["next_cursor"])["records"]) == 1
    finally:
        world.close()


def test_household_paperwork_deadlines_use_the_requested_civil_day_and_never_return_letters(tmp_path, monkeypatch):
    import json
    from datetime import UTC, datetime

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = OpsWorld(tmp_path)
    fixed = datetime(2026, 12, 18, 19, 0, tzinfo=UTC)
    world.clock = lambda: fixed
    core = world.build()
    try:
        for index, (day, state) in enumerate(
            (
                ("2026-12-17", "open"),
                ("2026-12-18", "open"),
                ("2026-12-19", "open"),
                ("2026-12-25", "open"),
                ("2026-12-26", "open"),
                ("2026-12-20", "resolved"),
                ("", "open"),
            )
        ):
            fields = {"status": state, "letter_notes": "PRIVATE_SYNTHETIC_BODY"}
            if day:
                fields["due_on"] = day
            core.edits.create(Record(f"letter-{index}", "admin", "2026-12-17", "PRIVATE_SYNTHETIC_TITLE", fields))

        def get(query, client="client-mac-0001", key=world.key):
            path = "/v1/attention" + query
            headers = sign_request(key, client, "GET", path, b"", fixed, version="1.1")
            out = core.api.handle(Request("GET", path, headers, b""))
            return out.status, json.loads(out.body)

        assert get("")[1] == {"items": [], "more": False}
        status, local = get("?paperwork_zone=Europe%2FAmsterdam")
        assert status == 200 and local == {"items": [], "more": False, "paperwork": {"overdue": 1, "today": 1, "next_seven_days": 2}}
        assert get("?paperwork_zone=Asia%2FKolkata")[1]["paperwork"] == {"overdue": 2, "today": 1, "next_seven_days": 2}
        assert get("?paperwork_zone=Unknown%2FZone")[0] == 400
        assert get("?paperwork_zone=UTC&paperwork_zone=UTC")[0] == 400
        assert get("?paperwork_zone=UTC", "phone-device-0001", world.device_key)[0] == 403
        assert "PRIVATE_SYNTHETIC" not in repr(local)

        original = core.api._reply

        def revoke_during_reply(*args, **kwargs):
            result = original(*args, **kwargs)
            if len(args) > 2 and args[2] == "AttentionList":
                world.clients.register("replacement-owner", world.device_key.public_key(), owner=True)
                world.clients.revoke("client-mac-0001")
            return result

        monkeypatch.setattr(core.api, "_reply", revoke_during_reply)
        status, refused = get("?paperwork_zone=UTC")
        assert status == 403 and "paperwork" not in refused
    finally:
        world.close()


def test_paperwork_deadlines_are_ordered_across_pages_before_the_page_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "RECORD_PAGE_SIZE", 2)
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        entries = (
            ("later", "2026-12-10", "open", "2026-12-30"),
            ("soonest", "2026-12-01", "open", "2026-12-05"),
            ("middle", "2026-12-07", "open", "2026-12-09"),
            ("undated", "2026-12-28", "open", ""),
            ("done", "2026-12-27", "resolved", "2026-12-01"),
        )
        for name, created, status, due in entries:
            core.edits.create(Record(name, "admin", created, f"Private case {name}", {"status": status, **({"due_on": due} if due else {})}))
        call = _api(world, core)
        route = "/v1/records/admin"
        first = call("GET", route)
        assert [row["id"] for row in first["records"]] == ["soonest", "middle"]
        second = call("GET", route + "?cursor=" + first["next_cursor"])
        assert [row["id"] for row in second["records"]] == ["later", "undated"]
        third = call("GET", route + "?cursor=" + second["next_cursor"])
        assert [row["id"] for row in third["records"]] == ["done"] and third["next_cursor"] is None
        core.edits.update("soonest", 1, fields={"status": "resolved"})
        assert "records" not in call("GET", route + "?cursor=" + first["next_cursor"], status=409)
        assert [row["id"] for row in call("GET", route)["records"]] == ["middle", "later"]
    finally:
        world.close()


def test_signed_home_attention_reports_bounds_and_the_review_area_instead_of_silent_truncation(tmp_path):
    from test_first_use_workflow import _api

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        assert call("GET", "/v1/attention")["more"] is False
        for index in range(13):
            core.edits.create(
                Record(
                    f"overlap-{index}",
                    "calendar",
                    "2026-12-18",
                    f"Synthetic event {index}",
                    {"starts": "2026-12-18T10:00:00+01:00", "ends": "2026-12-18T11:00:00+01:00"},
                )
            )
        capped = call("GET", "/v1/attention")
        assert capped["more"] is True and len(capped["items"]) == 50
        assert {item["area"] for item in capped["items"]} == {"calendar"}
        assert {item["kind"] for item in capped["items"]} == {"calendar_conflict"}
        assert len({item["key"] for item in capped["items"]}) == 50
    finally:
        world.close()


def test_attention_past_the_bound_with_obligations_says_more_instead_of_cutting_silently(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        for index in range(3):
            core.edits.create(
                Record(
                    f"overlap-{index}",
                    "calendar",
                    "2026-12-18",
                    f"Synthetic event {index}",
                    {"starts": "2026-12-18T10:00:00+01:00", "ends": "2026-12-18T11:00:00+01:00"},
                )
            )
        call = _api(world, core)
        assert call("GET", "/v1/attention")["more"] is False  # three overlaps, nothing to say about overflow
        obligations = [
            {
                "kind": "unpaid_invoice",
                "record_id": f"invoice-{i}",
                "title": f"Synthetic invoice {i}",
                "priority": "normal",
                "key": f"unpaid_invoice:invoice-{i}",
            }
            for i in range(50)
        ]
        monkeypatch.setattr(core.api, "_obligations", lambda: obligations)
        shown = call("GET", "/v1/attention")
        assert len(shown["items"]) == 50  # the contract's bound holds
        assert shown["items"] == obligations  # obligations come first, so the overflow is the calendar items
        assert shown["more"] is True  # the items not shown are said so, never cut silently
    finally:
        world.close()
