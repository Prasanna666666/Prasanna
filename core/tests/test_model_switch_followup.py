"""UC-L09: a model switch inside one conversation hands the earlier turn and its answer to the model that answers the follow-up, and the earlier
answer keeps the model that gave it. SYNTHETIC documents and the scripted stub runtime only; no model is loaded and no real model is measured."""

from __future__ import annotations

from test_model_choice import _ask, _start, owner  # the Core helpers of the choice tests
from test_model_choice_home import _follow_up, world  # noqa: F401  (the two-model Core fixture)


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
