"""Private Space pointers bind the exact shown task citation or owned record revision."""

from conftest import World, grant, request
from test_api import Harness
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.workspace import Workspace

ITEMS = "/v1/spaces/items"


def test_space_pin_discovers_recorded_deadline_does_not_duplicate_source_and_withholds_after_edit(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        api = _api(world, core)
        record = {
            "id": "p1",
            "date": "2026-10-10T00:00:00+00:00",
            "title": "Synthetic deployment checklist",
            "fields": {"due_on": "2026-11-25", "status": "open", "deliverable": "Signed checklist"},
        }
        assert api("GET", ITEMS + "?space=projects")["discovery"]["items"] == []
        assert api("GET", ITEMS + "?space=unrecognized", status=400)["code"] == "invalid_request"
        created = api("POST", "/v1/actions", {"action": "projects.create", "payload": record, "idempotency_key": "test-space-project"})
        assert created["status"] == "done"
        first = api("GET", ITEMS + "?space=projects")
        assert first["discovery"]["items"][0] == {
            "reference": "p1",
            "title": record["title"],
            "date": "2026-11-25",
            "version": 1,
            "reason": "recorded_project_deadline",
        }
        pin_request = {"space": "projects", "kind": "record", "reference": "p1", "version": 1}
        pin = api("POST", ITEMS, pin_request)
        assert api("POST", ITEMS, pin_request) == pin
        assert api("GET", ITEMS + "?space=travel")["items"] == []
        listed = api("GET", ITEMS + "?space=projects")["items"]
        assert len(listed) == 1 and listed[0]["version"] == 1
        read = api("POST", "/v1/spaces/record", {"space": "projects", "reference": "p1", "version": 1})
        assert read["fields"] == {"due_on": "2026-11-25", "status": "open", "deliverable": "Signed checklist"}
        assert (
            api(
                "POST",
                "/v1/actions",
                {
                    "action": "projects.edit",
                    "payload": {"id": "p1", "expected_version": 1, "fields": {"due_on": "2026-11-26"}},
                    "idempotency_key": "edit-space-project",
                },
            )["status"]
            == "done"
        )
        pointer = {"space": "projects", "item_id": pin["item_id"]}
        hidden = api("POST", "/v1/spaces/open", pointer)
        assert hidden == {"item_id": pin["item_id"], "kind": "record", "available": False}
        assert api("POST", "/v1/spaces/remove", pointer) == {"removed": True}
        assert api("GET", ITEMS + "?space=projects")["discovery"]["items"][0]["date"] == "2026-11-26"
        assert api("GET", ITEMS + "?space=projects&space=travel", status=400)["code"] == "invalid_request"
    finally:
        world.close()


def test_space_citation_reopens_across_restart_but_never_carries_restored_or_withdrawn_access(tmp_path):
    authorized = grant("finance", sensitivity="restricted")
    world = World(tmp_path, [authorized])
    world.model.answer_text, world.model.quote = "Statement balance 99999.99", "99999.99"
    owner = Harness(world)
    workspace = Workspace(
        world.store, world.service, None, world.clock, lambda key: authorized["grant_id"] if key == "finance" and not authorized["revoked"] else None
    )
    owner.api._workspace = workspace
    phone = Harness(world, owner=False)
    phone.api._workspace = workspace
    created = owner.json("POST", "/v1/tasks", request(["finance"]), version="1.1")
    assert created[0] == 201
    task = created[1]["task_id"]
    world.service.run(task)
    status, passage = owner.json("GET", f"/v1/tasks/{task}/citations/0", version="1.1")
    assert status == 200 and passage["why"]["checked"]
    data = {"space": "investments", "kind": "answer", "reference": task, "citation_index": 0, "expected_version": passage["evidence"]["version_sha256"]}
    assert phone.json("POST", ITEMS, data, version="1.1")[0] == 403
    assert phone.json("GET", ITEMS + "?space=investments", version="1.1")[0] == 403
    assert owner.json("POST", ITEMS, data | {"space": "projects"}, version="1.1")[0] == 403
    assert owner.json("POST", ITEMS, data | {"expected_version": "f" * 64}, version="1.1")[0] == 409
    got = owner.json("POST", ITEMS, data, version="1.1")
    assert got[0] == 200
    pin = got[1]["item_id"]
    reference = {"space": "investments", "item_id": pin}
    world.restart()
    owner.api._service = world.service
    owner.api._workspace = Workspace(
        world.store, world.service, None, world.clock, lambda key: authorized["grant_id"] if key == "finance" and not authorized["revoked"] else None
    )
    visible = owner.json("POST", "/v1/spaces/open", reference, version="1.1")[1]
    assert visible["reference"] == task and visible["expected_version"] == data["expected_version"]
    authorized["revoked"] = True
    hidden = owner.json("GET", ITEMS + "?space=investments", version="1.1")[1]
    assert hidden["items"] == [{"item_id": pin, "kind": "answer", "available": False}]
    world.store.delete(task, world.clock())
    assert owner.json("GET", ITEMS + "?space=investments", version="1.1")[1]["items"] == []
    world.store.close()
