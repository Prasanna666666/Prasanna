"""UC-046: bounded home-host status and login-session proposal, no native Mac claims."""

from __future__ import annotations

import pytest
from atlas_host_recovery_web import CAPABILITIES, HostStartRefused, observe, panel, refusal_codes_match_launcher, startup_state


class OwnerLink:
    def __init__(self, available=True):
        self.available = available
        self.calls = []

    def fetch(self, path):
        self.calls.append(path)
        return {"capabilities": []} if self.available else None


def test_locked_start_truthful_offline_and_current_owner_reconnect():
    locked = HostStartRefused(6)
    assert locked.state == "needs_owner_signin" and str(locked) == "The Core did not start."
    shown = panel(None, locked.state)
    assert "Home Mac needs owner sign-in" in shown and "No auto-login or FileVault change" in shown
    link = OwnerLink(available=False)
    assert observe(link, locked.state).state == "unavailable"  # stale local refusal is not evidence for a later connection
    assert "cause is not known" in panel(link)
    assert link.calls == [CAPABILITIES, CAPABILITIES]
    link.available = True
    resumed = panel(link, locked.state)
    assert "Private Core responding" in resumed and "Open Activity" in resumed
    assert "A connection is not proof that a task finished" in resumed
    link.available = False
    assert "Home Core unavailable" in panel(link)


@pytest.mark.parametrize(
    ("code", "state"),
    [(5, "busy"), (6, "needs_owner_signin"), (8, "not_key_owner"), (9, "private_socket_unavailable"), (4, "unavailable"), (None, "unavailable")],
)
def test_current_local_exit_classification_matches_actual_launcher_codes(code, state):
    assert startup_state(code) == state
    assert refusal_codes_match_launcher()
    assert startup_state(None, timed_out=True) == "startup_timeout"


def test_invalid_or_unconnected_probe_never_claims_online():
    class Reader:
        def fetch(self, path):
            return {}

    assert observe(Reader()).state == "unavailable"
    assert observe(None, "online").state == "unavailable"
    assert "No new task or completion is claimed" in panel(None)


def test_synthetic_host_restart_reuses_before_reconnect_no_duplicate_task(tmp_path):
    """Portable durable Core simulation, not a real Mac or FileVault test."""
    from conftest import World, grant, request
    from test_api import Harness

    from atlas_core.service import SimulatedCrash

    world = World(tmp_path, [grant("documents")])
    body = request(key="owner-host-reconnect")
    owner = Harness(world)
    status, created = owner.json("POST", "/v1/tasks", body, version="1.1")
    assert status == 201
    task = created["task_id"]
    world.faults.armed.add("after:retrieved")
    with pytest.raises(SimulatedCrash):
        world.service.run(task)
    assert observe(None).state == "unavailable"  # remote client knows no precise reboot cause
    world.restart()
    reconnected = Harness(world)
    found, record = reconnected.json("GET", f"/v1/tasks/{task}", version="1.1")
    assert found == 200 and record["checkpoint_step"] == "retrieved" and record["state"] == "queued"
    again, same = reconnected.json("POST", "/v1/tasks", body, version="1.1")
    assert again == 200 and same["task_id"] == task
    assert world.service.run(task)["state"] == "completed"
    done, receipt = reconnected.json("GET", f"/v1/tasks/{task}/receipt", version="1.1")
    assert done == 200 and receipt["terminal_state"] == "completed"
    assert world.retriever.calls == ["documents"]


@pytest.mark.parametrize(("exit_code", "state"), [(5, "busy"), (6, "needs_owner_signin"), (8, "not_key_owner"), (9, "private_socket_unavailable")])
def test_actual_local_setup_preserves_typed_child_refusal(tmp_path, exit_code, state):
    import sys

    from atlas_core_setup import start_core

    fake = tmp_path / "fake_core.py"
    fake.write_text("import sys\nsys.stdin.readline()\nraise SystemExit(" + str(exit_code) + ")\n")
    with pytest.raises(HostStartRefused) as refused:
        start_core([sys.executable, str(fake)], timeout=5)
    assert refused.value.state == state
    assert panel(None, refused.value.state)  # status is ready for an existing settings/activity panel
