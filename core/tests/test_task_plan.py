"""UC-061 / UC-062: POST /v1/task-plan over a real signed Core with a SCRIPTED model, and the website's /do page using it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_tasks_web as tasks_web
from atlas_client import ClientError
from test_memory import MemoryWorld
from test_web_tasks import COMPARE, DESKTOP, SHOP, Driver, Home, approval_of, fake_tasks

from atlas_core.api import Request
from atlas_core.gate import ModelAnswer, ModelUnavailable, plan_for_task
from atlas_core.identity import sign_request
from atlas_core.mlx_runtime import TASK_PLAN_INSTRUCTIONS, build_prompt, parse_answer
from atlas_core.task_plan import plan_owner_task

PAGE = f"{SHOP}/kettle"
BROWSER = {"kind": "browser", "task": "Compare kettles under 40", "pages": [PAGE], "terms": ["Price"], "fact_names": ["full_name"]}
EDIT = {"kind": "desktop", "task": "Write my list", "app": "TextEdit", "text": "milk", "button": ""}


class Model:
    """A scripted model gateway: it keeps the prompt the installed model would be given and replies with `reply`."""

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def generate(self, context):
        self.prompts.append(build_prompt(context))
        if self.reply is None:
            raise ModelUnavailable("no_model")
        return parse_answer(self.reply, context)


def test_the_installed_models_prompt_carries_the_instructions_and_the_owners_choices_only():
    model = Model("{}")
    plan_owner_task(model, BROWSER)
    assert model.prompts[0].startswith(TASK_PLAN_INSTRUCTIONS["browser_task"]) and PAGE in model.prompts[0] and "full_name" in model.prompts[0]
    assert plan_for_task(Model('{"steps": []}'), "desktop_task", "x") == '{"steps": []}'  # a plan has no "answer" key, so it arrives as written


def test_a_checked_browser_plan_is_returned_and_one_outside_the_owners_choices_is_not():
    good = {"sources": [PAGE], "terms": ["Price"], "constraints": [{"label": "Price", "max": 40}]}
    out = plan_owner_task(Model(f"Here is the plan: {json.dumps(good)}"), BROWSER)
    assert out["state"] == "planned" and out["sources"] == [PAGE] and out["constraints"] == good["constraints"]
    form = {"url": PAGE, "control": "#go", "fields": {"#n": "full_name"}}
    for bad in (
        {**good, "sources": [f"{SHOP}/other"]},
        {**good, "form": form},  # the owner gave no form
        {**good, "constraints": [{"label": "Price", "max": 900}]},
        "no json at all",
    ):
        reply = plan_owner_task(Model(bad if isinstance(bad, str) else json.dumps(bad)), BROWSER)
        assert reply["state"] == "not_planned" and reply["sources"] == []
    given = {**BROWSER, "form": {"url": PAGE, "control": "#go", "fields": [{"selector": "#n", "fact": "full_name"}]}}
    assert plan_owner_task(Model(json.dumps({**good, "form": form})), given)["form"] == given["form"]
    assert plan_owner_task(Model(None), BROWSER)["state"] == "model_unavailable"


def test_desktop_steps_are_returned_only_when_they_pass_the_check():
    out = plan_owner_task(Model('{"steps": [{"action": "type", "text": "milk"}]}'), EDIT)
    assert out["state"] == "planned" and out["steps"] == [{"action": "type", "value": "milk"}]
    assert plan_owner_task(Model('{"steps": [{"action": "type", "text": "x", "app": "Mail"}]}'), EDIT)["state"] == "not_planned"


@pytest.fixture
def world(tmp_path):
    made = MemoryWorld(tmp_path)
    core = made.build()
    replies = {"browser_task": json.dumps({"sources": [PAGE], "terms": ["Warranty"]}), "desktop_task": '{"steps": [{"action": "type", "text": "model text"}]}'}
    asked = []

    def generate(context):
        asked.append(context)
        return ModelAnswer(text=replies[context.purpose])

    core.gateway.generate = generate
    core.start()
    yield made, core, asked
    made.close()


def test_the_signed_route_serves_the_owner_under_1_1_only(world):
    made, _core, asked = world
    client = made.client()
    out = client.post_json("/v1/task-plan", BROWSER)
    assert out["state"] == "planned" and out["terms"] == ["Warranty"] and asked[0].passages == ()
    for body in ({**BROWSER, "extra": 1}, {**BROWSER, "pages": []}, {"kind": "desktop", "task": "x", "app": "Mail", "text": "", "button": ""}):
        with pytest.raises(ClientError):
            client.post_json("/v1/task-plan", body)

    def signed(body, key, client_id, version="1.1"):
        raw = json.dumps(body).encode()
        headers = sign_request(key, client_id, "POST", "/v1/task-plan", raw, made.clock(), version=version)
        return _core.api.handle(Request("POST", "/v1/task-plan", headers, raw)).status

    assert signed(BROWSER, made.device_key, "phone-device-0001") == 403  # a paired device is not the owner
    assert signed(BROWSER, made.key, "client-mac-0001", version="1.0") == 404  # not a 1.0 route
    assert len(asked) == 1


def test_a_normal_launch_plans_both_tasks_with_the_model_through_the_core(world, tmp_path):
    made, _core, asked = world
    link = atlas_core_link.CoreLink(made.client())
    fetch = link.fetch
    link.fetch = lambda path: {"enabled": True} if path == tasks_web.RESEARCH_PATH else fetch(path)  # no real search service here
    driver = Driver()
    browser_tasks, _browser = fake_tasks(desktop_on=True, driver=driver, lister=lambda: [{"app": "TextEdit", "title": "Draft"}])
    folder = tmp_path / "site"
    folder.mkdir()
    web = Home(folder, browser_tasks, link)
    try:
        web.call("/do/browser/start", COMPARE)
        page = web.settled()
        assert "Plan from: local model." in page and "<q>Warranty: 2 years</q>" in page
        page = web.call("/do/desktop/start", DESKTOP)
        assert "Plan from: local model." in page and "text: model text" in page
        web.call("/do/desktop/approve", {"approval": approval_of(page)})
        assert driver.calls == [("type", "model text")]
        assert [c.purpose for c in asked] == ["browser_task", "desktop_task"]
    finally:
        web.close()


def test_an_empty_field_for_the_other_kind_of_step_does_not_spoil_a_desktop_plan():
    plan = plan_owner_task(Model('{"steps": [{"action": "type", "text": "milk", "button": ""}]}'), EDIT)
    assert plan["steps"] == [{"action": "type", "value": "milk"}]
    assert plan_owner_task(Model('{"steps": [{"action": "type", "text": "milk", "button": "Send"}]}'), EDIT)["state"] == "not_planned"
