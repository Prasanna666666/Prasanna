"""UC-L09: a model switch inside one conversation hands the earlier turn and its answer to the model that answers the follow-up, and the earlier
answer keeps the model that gave it. SYNTHETIC documents and the scripted stub runtime only; no model is loaded and no real model is measured."""

from __future__ import annotations

import hashlib
import re
import uuid
from urllib.parse import urlencode

import atlas_client
import atlas_photos
import pytest
from test_home_attachment import QUESTION, attached, drawn, raw
from test_model_choice import _ask, _start, owner  # the Core helpers of the choice tests
from test_model_choice_home import _follow_up, home, world  # noqa: F401  (the two-model Core and the Home server fixtures)


def _record(world):  # noqa: F811
    """Wrap the scripted runtime so every model call records the model id and the context it was given."""
    calls: list[tuple[str, object]] = []
    original = world.runtime.complete

    def complete(model_id, context, max_context, should_stop=lambda: False, **budget):
        calls.append((model_id, context))
        return original(model_id, context, max_context, should_stop, **budget)

    world.runtime.complete = complete
    return calls


def test_a_follow_up_after_a_model_switch_is_given_the_earlier_turn_and_its_answer(world):  # noqa: F811
    core = _start(world)
    owner(world).set_mode("research")
    owner(world).set_model_choice("deep-1")
    calls = _record(world)
    first, before = _ask(world, core)  # the first question, answered by deep-1
    owner(world).set_model_choice("primary-1")
    second, after = _follow_up(world, core, first)  # the follow-up, after the switch, in the same conversation
    assert before["model"]["model_id"] == "deep-1" and after["model"]["model_id"] == "primary-1"
    follow_calls = [(model_id, context) for model_id, context in calls if model_id == "primary-1"]
    assert follow_calls, "the follow-up must reach the chosen primary model"
    _, follow_context = follow_calls[-1]
    turns = list(follow_context.turns)
    assert len(turns) == 1, "exactly the one earlier turn of this conversation is carried"
    earlier_question, earlier_answer = turns[0]
    assert earlier_question == world.question("en-total")[0]  # the earlier question text
    assert earlier_answer, "the earlier answer is carried, not left empty"
    assert core.service.conversation_marks(second) == {"conversation_id": first}
    assert core.service.answer_v11(first) == before  # the earlier answer, its model and evidence are unchanged


DEPENDENT = "And when is it due?"  # a changed question that names nothing to search for


def test_a_dependent_follow_up_with_a_changed_question_keeps_the_earlier_evidence_after_a_switch(world):  # noqa: F811
    core = _start(world)
    owner(world).set_mode("research")
    owner(world).set_model_choice("deep-1")
    calls = _record(world)
    first, before = _ask(world, core)
    earlier = {c["evidence"]["source_id"] for c in before["citations"]}
    assert earlier
    owner(world).set_model_choice("primary-1")
    _, scope = world.question("en-total")
    client = world.client()
    record = client.post_json(
        "/v1/tasks",
        {
            "objective": DEPENDENT,
            "source_scope": scope,
            "budget": {"max_seconds": 120, "max_retries": 1},
            "idempotency_key": uuid.uuid4().hex,
            "follow_up_of": first,
        },
    )
    client.result(str(record["task_id"]))
    model_id, context = calls[-1]
    assert model_id == "primary-1" and context.question == DEPENDENT
    assert earlier <= {p["evidence"]["source_id"] for p in context.passages}  # the earlier evidence is in the new model's context
    assert [q for q, _ in context.turns] == [world.question("en-total")[0]]


PICKED = "Synthetic repair invoice.\nRepair invoice total: EUR 120.00\nPlease pay by 2027-03-01.\n"


def _picked(client, **extra):
    digest = hashlib.sha256(PICKED.encode()).hexdigest()
    return client.post_json("/v1/picked-text/ask", {"text": PICKED, "original_sha256": digest, "question": DEPENDENT, **extra})


def test_a_question_about_an_attached_file_keeps_the_conversation_under_the_chosen_model(world):  # noqa: F811
    core = _start(world)
    owner(world).set_mode("research")
    owner_client = owner(world)  # a picked file is the owner's own request, so the conversation is the owner's
    first = owner_client.ask(*world.question("en-total"))
    owner_client.result(first)
    before = core.service.answer_v11(first)
    owner_client.set_model_choice("primary-1")
    calls = _record(world)
    _picked(owner_client, follow_up_of=first)
    model_id, context = calls[-1]
    assert model_id == "primary-1"
    assert context.turns == ((world.question("en-total")[0], before["answer"]),)  # the conversation, not the file alone
    assert any("Repair invoice total" in p["text"] for p in context.passages)  # and the attached file as the evidence
    _picked(owner_client)
    assert calls[-1][1].turns == ()  # a new question about a file carries no conversation


def test_an_attached_question_never_continues_a_conversation_the_owner_did_not_ask(world):  # noqa: F811
    core = _start(world)
    theirs, _ = _ask(world, core)  # another client's conversation
    calls = _record(world)
    for previous in (theirs, "task-20991231-none"):
        with pytest.raises(atlas_client.ClientError):
            _picked(owner(world), follow_up_of=previous)
    assert calls == []


def test_the_home_attach_question_sends_the_shown_conversation(home):  # noqa: F811
    _, core, web = home
    status, asked, _ = raw(web, "POST", "/chat", urlencode({"q": QUESTION}), "application/x-www-form-urlencoded")
    assert status == 303
    task_id = re.search(r"task=([A-Za-z0-9_-]{8,64})", asked).group(1)
    web.call("GET", asked)
    seen: list[str] = []
    original = core.service.conversation_turns
    core.service.conversation_turns = lambda previous, client: seen.append(previous) or original(previous, client)
    token, _ = attached(web, "repair.txt", PICKED.encode())
    status, _, _ = raw(web, "POST", "/model-choice", urlencode({"choice": "primary-1", "task": task_id, "attached": token}))
    assert status == 303
    page = web.call("POST", "/chat", {"q": QUESTION, "attached": token, "follow": task_id})
    assert seen == [task_id] and "primary-1: You chose this model" in page
    token, _ = attached(web, "repair.txt", PICKED.encode())
    web.call("POST", "/chat", {"q": QUESTION, "attached": token, "follow": task_id, "temporary": "1"})
    assert seen == [task_id]  # a temporary chat does not continue an ordinary conversation


def test_a_picture_with_truly_no_words_read_stays_attached_through_a_switch_and_nothing_is_sent_to_a_model(home, monkeypatch):  # noqa: F811
    world_, core, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [])
    token, _ = attached(web, "blank.png", drawn(" "))
    status, where, _ = raw(web, "POST", "/model-choice", urlencode({"choice": "primary-1", "attached": token, "draft": DEPENDENT}))
    assert status == 303 and f"attached={token}" in where
    calls: list[str] = []
    core.service.conversation_turns = lambda *_: calls.append("turns") or ()
    asked_models = _record(world_)
    page = web.call("POST", "/chat", {"q": DEPENDENT, "attached": token})
    assert "<section class='answer'>" not in page and f"name='attached' value='{token}'" in page
    assert calls == [] and asked_models == []
