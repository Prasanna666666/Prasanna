"""The shipping Core gives real Ask tasks priority over optional and maintenance work."""

import os
import threading
from types import SimpleNamespace

import pytest
from conftest import request
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.intelligence import Preempted
from atlas_core.isolated import IsolatedEngine


def test_a_signed_question_can_finish_while_a_backup_is_blocked_and_goes_ahead_of_highlights(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    entered, release = threading.Event(), threading.Event()

    def waiting_backup():
        entered.set()
        assert release.wait(5)

    maintenance = threading.Thread(target=core._maintenance_round)
    try:
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        optional = core.service.highlights()["task_id"]
        monkeypatch.setattr(core, "backups", SimpleNamespace(tick=waiting_backup))
        maintenance.start()
        assert entered.wait(2)

        signed = _api(world, core)
        objective, scope = world.question("en-total")
        task = signed("POST", "/v1/tasks", request(scope=scope, objective=objective), status=201)["task_id"]
        assert core.tasks.next_work() == (task, False)
        core._task_round()
        assert core.tasks.record(task)["state"] == "completed"
        assert core.tasks.next_work() == (optional, True) and not release.is_set()
        signed("POST", "/v1/tasks", request(key="highlights-pretend-owner", scope=scope, objective=objective), status=400)
    finally:
        release.set()
        maintenance.join(3)
        world.close()


def test_background_model_poll_checks_interactive_demand_even_before_the_first_token(monkeypatch):
    engine = IsolatedEngine()
    read_end, write_end = os.pipe()
    interactive = threading.Event()
    killed = []
    with os.fdopen(read_end, "rb") as stalled:
        engine._proc = SimpleNamespace(stdout=stalled)
        monkeypatch.setattr(engine, "close", lambda: killed.append(True))

        def nothing_yet(inputs, writes, errors, timeout):
            assert timeout <= 0.05
            interactive.set()
            return [], [], []

        monkeypatch.setattr("atlas_core.isolated.select.select", nothing_yet)
        try:
            with pytest.raises(Preempted):
                engine._read(10, interactive.is_set)
            assert killed == []  # the model stays loaded; `_stream` cancels the request and closes only a worker that does not stop
        finally:
            os.close(write_end)
