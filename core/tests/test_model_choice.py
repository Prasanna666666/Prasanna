"""PRD-4-06 / UC-L09 model choice: the owner picks `auto` or ONE eligible local model. An explicit choice is the whole route (no other model answers in its place, a failed or
ineligible model is refused and named), a task keeps the choice it was asked under, an ineligible model cannot be chosen, the answer's Details say whether the model was
chosen by Auto or by the owner, and the conversation carries over a change of model. Scripted stub models and synthetic documents only; no real model is loaded."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World, atlas_client
from test_intelligence import context
from test_intelligence import world as gateway_world

from atlas_core.gate import ModelUnavailable
from atlas_core.intelligence import Signals
from atlas_core.service import FaultInjector

OWNER = "owner-mac-0001"


class ChoiceAt(FaultInjector):
    """Calls `action` once, the first time the pipeline passes `boundary` (here: just before the model is called)."""

    def __init__(self, boundary: str, action) -> None:
        super().__init__()
        self.boundary, self.action = boundary, action

    def hit(self, name: str) -> None:
        super().hit(name)
        if name == self.boundary and self.action is not None:
            action, self.action = self.action, None
            action()


# -- routing: the explicit choice is the whole chain -------------------------------------------------------------------------------------------


def test_an_explicit_choice_routes_to_that_model_alone_not_to_the_primary_chain(tmp_path):
    gw, *_ = gateway_world(tmp_path)
    route = gw._router.route(Signals(choice="tfb"))
    assert route.chain == ("tfb",)  # the owner's text fallback, with no primary or multimodal model after it
    assert gw._router.route(Signals()).chain == ("prim", "mfb", "tfb")  # Auto is unchanged


def test_an_explicit_choice_that_fails_is_refused_and_no_other_model_answers(tmp_path):
    gw, rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals(choice="tfb")
    rt.fail = {"tfb"}
    with pytest.raises(ModelUnavailable) as e:
        gw.generate(context()[0])
    assert e.value.args == ("no_model",)  # refused, not swapped for the primary or the multimodal model
    assert "prim" not in rt.loaded() and "mfb" not in rt.loaded() and ("load", "prim") not in rt.history


def test_an_explicit_choice_the_request_cannot_use_or_the_mode_forbids_is_refused(tmp_path):
    gw, *_ = gateway_world(tmp_path)
    with pytest.raises(ModelUnavailable) as e:
        gw._router.route(Signals(choice="tfb", needs=frozenset({"text", "image"})))  # the text fallback cannot read an image
    assert e.value.args == ("model_not_selectable",)
    with pytest.raises(ModelUnavailable) as e:
        gw._router.route(Signals(choice="nope"))  # not in the signed manifest
    assert e.value.args == ("model_not_selectable",)
    with pytest.raises(ModelUnavailable) as e:
        gw._router.route(Signals(choice="deep"))  # the deep tier only in Research mode
    assert e.value.args == ("model_not_selectable",)
    assert gw._router.route(Signals(mode="research", choice="deep")).chain == ("deep",)


# -- the Core: the owner's choice, eligibility, pinning, Details and carry-over -----------------------------------------------------------------


OWNER_ID = "owner-mac-0001"


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, deep=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER_ID, w.owner_key.public_key(), owner=True)
    yield w
    w.close()


def owner(w: World) -> atlas_client.AtlasClient:
    return atlas_client.AtlasClient(str(w.sock), w.owner_key, OWNER_ID, clock=w.clock)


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


def test_the_choice_starts_at_auto_and_lists_only_eligible_local_models(world):
    core = _start(world)
    state = owner(world).model_choice()
    assert state["choice"] == "auto"
    assert [m["model_id"] for m in state["eligible"]] == ["primary-1"]  # the deep tier is not listed outside Research mode
    assert state["eligible"][0] == {"model_id": "primary-1", "role": "primary", "runtime": "stub"}
    core.mode.set("research")
    assert [m["model_id"] for m in owner(world).model_choice()["eligible"]] == ["deep-1", "primary-1"]


def test_an_explicit_choice_is_used_for_the_next_task_and_the_details_say_the_owner_chose_it(world):
    core = _start(world)
    _auto, auto_answer = _ask(world, core)
    assert auto_answer["activity"]["model_selection"] == "auto"
    assert owner(world).set_model_choice("primary-1")["choice"] == "primary-1"
    task, answer = _ask(world, core)
    assert answer["model"]["model_id"] == "primary-1"
    assert answer["activity"]["model_selection"] == "owner"
    assert core.service.answer_v11(task)["activity"]["model_calls"] == 1  # one model call, the chosen one


def test_an_ineligible_or_unknown_choice_is_refused_and_nothing_changes(world):
    core = _start(world)
    admin = owner(world)
    with pytest.raises(atlas_client.ClientError) as e:
        admin.set_model_choice("deep-1")  # the deep tier is not eligible outside Research mode
    assert e.value.code == "conflict" and admin.model_choice()["choice"] == "auto"
    with pytest.raises(atlas_client.ClientError) as e:
        admin.set_model_choice("cloud-gpt")  # not an imported local model
    assert e.value.code == "conflict" and admin.model_choice()["choice"] == "auto"
    _task, answer = _ask(world, core)
    assert answer["model"]["model_id"] == "primary-1" and answer["activity"]["model_selection"] == "auto"
    assert "deep-1" not in world.runtime.loaded()


def test_a_task_already_asked_keeps_its_choice_when_the_owner_switches_while_it_runs(world):
    core = _start(world)
    owner(world).set_model_choice("primary-1")
    assert owner(world).set_mode("research") == "research"
    owner(world).set_model_choice("deep-1")
    core.service._d.faults = ChoiceAt("before:drafted", lambda: core.model_choice.set("primary-1"))
    _first, first = _ask(world, core)  # asked under deep-1; the owner switches to primary-1 before the model call
    assert first["model"]["model_id"] == "deep-1"
    _second, second = _ask(world, core)
    assert second["model"]["model_id"] == "primary-1"  # the next task uses the newly chosen model


def test_the_earlier_conversation_carries_over_a_change_of_model(world):
    core = _start(world)
    first, before = _ask(world, core)
    passage_before = core.service.passage(first, 0)
    owner(world).set_model_choice("primary-1")
    second, after = _ask(world, core)
    assert core.service.answer_v11(first) == before  # the earlier answer, its citations and its model are unchanged
    assert core.service.passage(first, 0) == passage_before  # and its evidence still inspects exactly
    assert before["model"]["model_id"] == after["model"]["model_id"] == "primary-1"
    history = owner(world).conversations()
    assert {item["task_id"] for item in history["items"]} == {first, second} and all(item["answer"] == "ready" for item in history["items"])


def test_the_choice_is_refused_to_a_client_that_is_not_the_owner(world):
    _start(world)
    other = Ed25519PrivateKey.generate()
    world.clients.register("reader-0001", other.public_key(), owner=False)
    reader = atlas_client.AtlasClient(str(world.sock), other, "reader-0001", clock=world.clock)
    with pytest.raises(atlas_client.ClientError):
        reader.set_model_choice("primary-1")
    assert owner(world).model_choice()["choice"] == "auto"


# -- the Home picker and the Details line (PRD-4-06): what the owner sees -----------------------------------------------------------------------


def test_the_home_picker_offers_auto_and_only_the_models_the_core_lists():
    import atlas_home_web

    state = {"choice": "primary-1", "eligible": [{"model_id": "primary-1", "role": "primary", "runtime": "stub"}]}
    picker = atlas_home_web.model_picker(state)
    assert "action='/model-choice'" in picker and "<option value='auto'>Auto: Atlas chooses</option>" in picker
    assert "<option value='primary-1' selected>primary-1 (role: primary)</option>" in picker
    assert "deep-1" not in picker  # a model the Core does not list is never offered
    assert "Core is not connected" in atlas_home_web.model_picker(None) and "action='/model-choice'" not in atlas_home_web.model_picker(None)
    hostile = atlas_home_web.model_picker({"choice": "auto", "eligible": [{"model_id": "<b>x", "role": "primary"}]})
    assert "<b>x" not in hostile and "&lt;b&gt;x" in hostile


def test_the_details_say_whether_auto_or_the_owner_chose_the_model():
    import atlas_chat_web

    model = {"model_id": "primary-1", "role": "primary", "runtime": "stub", "route_reason": "primary_model"}
    owner_chose = atlas_chat_web._details({"model": model, "activity": {"model_calls": 1, "model_selection": "owner"}}, {})
    auto_chose = atlas_chat_web._details({"model": model, "activity": {"model_calls": 1, "model_selection": "auto"}}, {})
    unstated = atlas_chat_web._details({"model": model, "activity": {"model_calls": 1}}, {})
    assert "You chose this model" in owner_chose and "Auto: Atlas chose this model" in auto_chose
    assert "Model choice" not in unstated  # an answer from before the choice was recorded shows no choice line


def test_the_served_model_choice_route_matches_what_openapi_1_1_documents(world):
    import yaml
    from test_contracts_v11 import OPENAPI_11_PATH

    from atlas_core import contracts

    documented = yaml.safe_load(OPENAPI_11_PATH.read_text())["paths"]["/v1/model-choice"]
    assert set(documented) == {"get", "post"}
    for operation in documented.values():
        assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/ModelChoiceState")
    _start(world)
    for reply in (owner(world).model_choice(), owner(world).set_model_choice("primary-1")):
        contracts.validate("ModelChoiceState", reply, "1.1")  # the real route, through the signed client
    with pytest.raises(atlas_client.ClientError) as refused:
        owner(world).set_model_choice("cloud-gpt")
    assert str({"conflict": 409}.get(refused.value.code)) in documented["post"]["responses"]
