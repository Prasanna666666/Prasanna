"""One owner-requested view of the connected project's records, without external writes."""

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets
from atlas_core.work_projects import project_snapshot

PATH = "/v1/work/projects"


def item(identity, state, dependencies=()):
    return {"id": identity, "title": "Project " + identity, "stage": state, "due": None,
            "deliverable": "Design notes", "blocker": "Awaiting review" if state == "blocked" else "", "depends_on": list(dependencies)}  # fmt: skip


class Bridge:
    revoke = None

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        assert scope == "projects"
        if self.revoke:
            self.revoke()
        return {"projects": [item("alpha", "blocked", ["beta"]), item("beta", "active")], "more": True}

    def act(self, *args):
        raise AssertionError("Project preview cannot write to the work service")


def test_project_preview_only_reads_for_owner_with_current_exact_link(tmp_path):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"work": bridge})
    try:
        call = _api(world, world.build())
        assert call("GET", PATH, signed=False, status=401)["code"] == "unauthenticated"
        assert call("GET", PATH)["state"] == "not_connected"
        call("POST", "/v1/connectors/work/connect", {"fields": {"address": "https://example.invalid", "token": "synthetic"}})
        snapshot = call("GET", PATH)
        assert snapshot["more"] and snapshot["projects"][0]["dependency_state"] == "pending"
        assert snapshot["projects"][0]["blocker"] == "Awaiting review"
        bridge.revoke = lambda: call("POST", "/v1/connectors/work/disconnect", {})
        assert call("GET", PATH) == {"state": "unavailable", "more": False, "projects": []}
    finally:
        world.close()


def test_transitive_missing_and_cycles_never_look_ready():
    data = project_snapshot(
        {
            "more": True,
            "projects": [
                item("alpha", "planned", ["a1"]),
                item("a1", "done", ["missing"]),
                item("beta", "active", ["b1"]),
                item("b1", "done", ["beta"]),
                item("gamma", "active", ["g1"]),
                item("g1", "done", ["g2"]),
                item("g2", "done"),
            ],
        }
    )
    state = {row["id"]: row["dependency_state"] for row in data["projects"]}
    assert state["alpha"] == "not_reported"
    assert state["beta"] == "conflict"
    assert state["gamma"] == "reported_done"


def test_private_project_details_do_not_leave_after_the_link_changes_during_encoding(tmp_path, monkeypatch):
    bridge = Bridge()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"work": bridge})
    try:
        core = world.build()
        own = _api(world, core)
        fields = {"fields": {"address": "https://example.invalid", "token": "synthetic"}}
        own("POST", "/v1/connectors/work/connect", fields)
        assert own("GET", PATH)["projects"]
        encode = core.api._reply

        def change_during_reply(status, value, contract, version="1.0"):
            reply = encode(status, value, contract, version)
            if contract == "ConnectedWorkProjects" and value["state"] == "available":
                own("POST", "/v1/connectors/work/disconnect", {})
                own("POST", "/v1/connectors/work/connect", fields)
            return reply

        monkeypatch.setattr(core.api, "_reply", change_during_reply)
        assert own("GET", PATH) == {"state": "unavailable", "projects": [], "more": False}
    finally:
        world.close()
