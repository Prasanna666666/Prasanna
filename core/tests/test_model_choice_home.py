"""PRD-4-06 / UC-L09 on the Home page: choosing a model for the next question keeps the SAME conversation (the question it follows), the file attached
to the composer, the typed question and the Temporary tick; the picker carries those through, and the Details line shows the selected and the effective
model, its role, runtime and routing reason, and the measured total duration (or says it is unavailable). SYNTHETIC values only; no model is loaded."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import atlas_chat_web
import atlas_home_web
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World

TASK = "task-20251225-ab12"
PICK = {"choice": "primary-1", "task": TASK, "attached": "tok123", "file": "notes.txt", "draft": "and the boiler?", "temporary": "1"}


def _query(location: str) -> dict[str, list[str]]:
    parts = urlsplit(location)
    assert parts.path == "/home"
    return parse_qs(parts.query)


def test_a_model_choice_returns_to_the_same_conversation_with_the_attachment_draft_and_temporary_mode():
    where = _query(atlas_home_web.model_return(PICK, "The next question will use model primary-1."))
    assert where["task"] == [TASK]  # the follow-up continues this conversation
    assert where["attached"] == ["tok123"] and where["file"] == ["notes.txt"]  # the file on the question stays
    assert where["draft"] == ["and the boiler?"]  # the typed question stays in the box
    assert where["temporary"] == ["1"]  # and so does the Temporary tick
    assert where["notice"] == ["The next question will use model primary-1."]


def test_a_model_choice_without_a_conversation_or_attachment_adds_nothing_else():
    where = _query(atlas_home_web.model_return({"choice": "auto"}, "The next question will use Auto."))
    assert set(where) == {"notice"}
    hostile = _query(atlas_home_web.model_return({"choice": "auto", "task": "../../etc", "draft": "x" * 5000}, "ok"))
    assert "task" not in hostile and len(hostile["draft"][0]) == 2000  # a malformed id is dropped; the draft is kept to the Home limit


def test_the_picker_keeps_the_conversation_and_the_question_box_through_the_switch():
    state = {"choice": "auto", "eligible": [{"model_id": "primary-1", "role": "primary", "runtime": "stub"}]}
    picker = atlas_home_web.model_picker(state, TASK)
    assert f"<input type='hidden' name='task' value='{TASK}'>" in picker
    page = atlas_home_web.home_page(_Site(), model_choice=state, follow=TASK).decode()
    assert f"name='task' value='{TASK}'" in page  # the picker is inside the same page as the conversation it continues
    assert "querySelectorAll('[form=\"home-ask\"]')" in page  # the composer's hidden fields (file, tick, follow) are copied into the picker
    assert "add('draft'" in page  # and the typed question, through the same script


def test_the_details_name_the_selected_and_effective_model_and_the_measured_duration():
    model = {"model_id": "deep-1", "role": "deep", "runtime": "stub", "route_reason": "deep_model"}
    record = {"created_at": "2026-12-25T10:00:00.000000Z", "updated_at": "2026-12-25T10:00:02.500000Z", "state": "completed"}
    answer = {
        "model": model,
        "activity": {
            "model_calls": 1,
            "model_selection": "owner",
            "input_tokens": 120,
            "output_tokens": 40,
            "first_token_ms": 310,
            "generation_ms": 1900,
            "tokens_per_second": 21.05,
        },
    }
    html = atlas_chat_web._details(answer, record)
    assert "You chose this model" in html and "deep-1" in html and "role: deep" in html and "runtime: stub" in html
    assert "deep model" in html  # the routing reason, in words
    assert "Total duration" in html and "2.5 s" in html  # measured by the Core clock, question to last update
    assert "Input tokens" in html and "120" in html and "Output tokens" in html and "40" in html
    assert "Time to first token" in html and "310 ms" in html and "21.05 tokens per second" in html
    assert "Model version" in html and "not reported" in html  # the 1.1 model record carries no version: said, not invented


def test_the_details_say_unavailable_when_the_duration_or_speed_was_not_measured():
    answer = {
        "model": {"model_id": "primary-1", "role": "primary", "runtime": "stub", "route_reason": "primary_model"},
        "activity": {"model_calls": 2, "model_selection": "auto"},
    }
    html = atlas_chat_web._details(answer, {"state": "completed"})
    assert "Total duration" in html and "unavailable" in html
    assert "Generation speed" in html and "unavailable" in html  # two calls: no single speed is stated
    assert "Input tokens" in html and "unavailable" in html


class _Site:
    core_link = None
    docs = None
    files = None
    mail_connect = None


# -- the Core: two distinct eligible models in one conversation, each answer keeps its own model ----------------------------------------------


from test_model_choice import _ask, _start, owner  # noqa: E402 - the Core helpers of the choice tests (synthetic documents, stub models)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, deep=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register("owner-mac-0001", w.owner_key.public_key(), owner=True)
    yield w
    w.close()


def test_two_distinct_eligible_models_answer_in_one_conversation_and_each_answer_keeps_its_model(world):
    core = _start(world)
    owner(world).set_mode("research")
    assert {m["model_id"] for m in owner(world).model_choice()["eligible"]} == {"deep-1", "primary-1"}  # two distinct descriptors
    owner(world).set_model_choice("deep-1")
    first, before = _ask(world, core)  # a question about the documents (a source)
    owner(world).set_model_choice("primary-1")
    second, after = _ask(world, core)  # the follow-up, after the switch
    assert before["model"]["model_id"] == "deep-1" and after["model"]["model_id"] == "primary-1"
    assert before["model"]["role"] == "deep" and after["model"]["role"] == "primary"
    assert core.service.answer_v11(first) == before  # the earlier answer, its model and its evidence are unchanged
    assert after["activity"]["model_selection"] == "owner" and after["activity"]["model_calls"] == 1
    assert {item["task_id"] for item in owner(world).conversations()["items"]} == {first, second}
