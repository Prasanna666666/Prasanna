"""UC-L09 Model switch: the owner's explicit model mode applies to the NEXT task only; a task already asked keeps the model mode it was asked under (even if the switch lands while it
is running); a mode whose model is not imported and verified is refused and nothing changes; every answer records which local model produced it; and the earlier conversation, its
answers and their evidence carry over unchanged. Fake (stub) models and synthetic documents only; no real model is loaded and owner-hardware quality is not claimed."""

from __future__ import annotations

import os

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World, atlas_client

from atlas_core.service import FaultInjector

OWNER = "owner-mac-0001"


class SwitchAt(FaultInjector):
    """Calls `action` once, the first time the pipeline passes `boundary` (here: just before the model is called)."""

    def __init__(self, boundary: str, action) -> None:
        super().__init__()
        self.boundary, self.action = boundary, action

    def hit(self, name: str) -> None:
        super().hit(name)
        if name == self.boundary and self.action is not None:
            action, self.action = self.action, None
            action()


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, deep=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER, w.owner_key.public_key(), owner=True)
    yield w
    w.close()


def owner(w: World) -> atlas_client.AtlasClient:
    return atlas_client.AtlasClient(str(w.sock), w.owner_key, OWNER, clock=w.clock)


def _start(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    return core


def _ask(world, core):
    client = world.client()
    task_id = client.ask(*world.question("en-total"))
    client.result(task_id)
    return task_id, core.service.answer_v11(task_id)


def test_a_switch_applies_to_the_next_task_only_and_a_task_already_asked_keeps_its_model(world):
    core = _start(world)
    admin = owner(world)
    assert admin.mode() == "default"
    core.service._d.faults = SwitchAt(
        "before:drafted", lambda: core.mode.set("research")
    )  # the owner switches while the first task is running, before its model call
    _first, first_answer = _ask(world, core)
    assert core.mode.get() == "research"
    assert first_answer["model"] == {
        "model_id": "primary-1",
        "role": "primary",
        "runtime": "stub",
        "route_reason": "primary_model",
        "version": "r1",  # the signed manifest revision (PRD-4-06)
    }  # it kept the mode it was asked under
    _second, second_answer = _ask(world, core)
    assert second_answer["model"] == {
        "model_id": "primary-1",
        "role": "primary",
        "runtime": "stub",
        "route_reason": "primary_model",
        "version": "r1",  # the signed manifest revision (PRD-4-06)
    }  # Research mode starts on the verified primary (DECISIONS 8.3); the deep tier is not an automatic choice
    assert world.runtime.loaded() == frozenset({"primary-1"})  # never two models resident
    assert admin.set_mode("default") == "default"
    _third, third_answer = _ask(world, core)
    assert third_answer["model"]["model_id"] == "primary-1"
    for answer in (first_answer, second_answer, third_answer):
        assert answer["verification"]["status"] == "verified"  # the same checks, whatever model wrote it


def test_the_earlier_conversation_and_its_evidence_carry_over_a_switch(world):
    core = _start(world)
    first, before = _ask(world, core)
    passage_before = core.service.passage(first, 0)
    assert owner(world).set_mode("research") == "research"
    second, after = _ask(world, core)
    assert core.service.answer_v11(first) == before  # the earlier answer, its citations and the model that wrote it are unchanged
    assert core.service.passage(first, 0) == passage_before  # and its evidence still inspects exactly
    assert before["model"]["model_id"] == "primary-1" and after["model"]["model_id"] == "primary-1"  # Research mode uses the primary first (DECISIONS 8.3)
    history = owner(world).conversations()
    assert {item["task_id"] for item in history["items"]} == {first, second} and all(item["answer"] == "ready" for item in history["items"])


def test_a_mode_whose_model_is_not_verified_is_refused_and_nothing_changes(world):
    core = _start(world)
    weights = world.tmp / "core" / "models" / "primary-1" / "w.safetensors"
    os.chmod(weights, 0o600)
    weights.write_bytes(b"x")  # the primary's files no longer match the signed manifest, so Research mode has no verified model to start on
    admin = owner(world)
    with pytest.raises(atlas_client.ClientError) as e:
        admin.set_mode("research")
    assert e.value.code == "conflict" and admin.mode() == "default" and core.mode.get() == "default"


def test_an_unverified_deep_model_does_not_block_research_and_is_never_loaded(world):
    core = _start(world)
    weights = world.tmp / "core" / "models" / "deep-1" / "w.safetensors"
    os.chmod(weights, 0o600)
    weights.write_bytes(b"x")  # the deep model's files no longer match the signed manifest
    admin = owner(world)
    assert admin.set_mode("research") == "research"  # Research starts on the verified primary
    _task, answer = _ask(world, core)
    assert answer["model"]["model_id"] == "primary-1" and "deep-1" not in world.runtime.loaded()  # the unverified model was never loaded


def test_research_mode_starts_on_the_primary_when_no_deep_model_is_installed(tmp_path):
    w = World(tmp_path)  # only the primary
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER, w.owner_key.public_key(), owner=True)
    try:
        core = w.build()
        core.start()
        assert owner(w).set_mode("research") == "research" and core.mode.get() == "research"  # no deep model is needed (DECISIONS 8.3)
    finally:
        w.close()


def test_a_task_asked_in_research_mode_keeps_it_when_the_owner_switches_back_while_it_runs(world):
    core = _start(world)
    core.service._d.faults = SwitchAt("before:drafted", lambda: core.mode.set("default"))
    assert owner(world).set_mode("research") == "research"
    _task, answer = _ask(world, core)  # asked in Research mode, switched back to Default before its model call
    assert (
        answer["model"]["model_id"] == "primary-1" and answer["model"]["route_reason"] == "primary_model"
    )  # Research mode uses the primary first; the mode it was asked under is kept


def test_signed_local_mode_switch_preserves_the_actual_route_in_an_existing_answer(world):
    from test_first_use_workflow import _api

    # Use the real Core and normal signed API in process; this does not replace their OS socket tests.
    w = world
    core = w.build()
    try:
        call = _api(w, core)
        w.enable(core, "documents")
        core.indexes["documents"].scan()
        core.indexes["documents"].run(40)
        text, _ = w.question("en-total")
        first = call(
            "POST",
            "/v1/tasks",
            {"objective": text, "source_scope": ["documents"], "idempotency_key": "portable-mode-1", "budget": {"max_seconds": 30, "max_retries": 0}},
            status=201,
        )["task_id"]
        core.mode.set("research")
        core.service.run(first)
        path = f"/v1/tasks/{first}/answer"
        old = call("GET", path)
        assert old["model"]["route_reason"] == "primary_model"
        second = call(
            "POST",
            "/v1/tasks",
            {"objective": text, "source_scope": ["documents"], "idempotency_key": "portable-mode-2", "budget": {"max_seconds": 30, "max_retries": 0}},
            status=201,
        )["task_id"]
        core.service.run(second)
        new = call("GET", f"/v1/tasks/{second}/answer")
        assert new["model"]["route_reason"] == "primary_model"  # Research mode uses the primary first (DECISIONS 8.3)
        assert old["citations"] and new["citations"]
        assert call("GET", path)["model"] == old["model"]
    finally:
        w.close()
