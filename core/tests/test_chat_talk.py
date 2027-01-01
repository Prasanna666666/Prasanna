"""CHAT-01: the model decides first whether a message needs the owner's records. What needs none is answered by the model itself, at once and in full."""

from __future__ import annotations

import json

import pytest
from test_home_plan_without_literal_hits import ask_on_home, body_text, site, world  # noqa: F401

from atlas_core import chat_plan
from atlas_core.answer import talk_reply
from atlas_core.gate import _CONTEXT_MINT, ModelAnswer, ModelContext
from atlas_core.mlx_runtime import build_prompt


def speaks(core, plan: dict, words: str, seen: list) -> None:
    def generate(token, context, now):
        seen.append(context)
        return ModelAnswer(json.dumps(plan) if context.purpose == "plan" else words)

    core.service._model.generate = generate


def test_a_greeting_is_answered_in_the_one_step_that_decides_and_reads_nothing(world, site, monkeypatch):  # noqa: F811
    core, seen, searched = world.open(), [], []
    monkeypatch.setattr(core.service._d.retriever, "search", lambda *asked: searched.append(asked) or [])
    monkeypatch.setattr(core.service, "_answer_with_web", lambda *args: pytest.fail("small talk must not invoke web tools"))
    monkeypatch.setattr(core.service, "_answer_with_skills", lambda *args: pytest.fail("small talk must not invoke specialist agents"))
    speaks(core, {"lookups": [], "reply": "Hi! What shall we do today?"}, "", seen)
    _, record, shown = ask_on_home(world, core, *site, "Hi")
    assert record["state"] == "completed" and searched == [] and [one.purpose for one in seen] == ["plan"]
    assert "Hi! What shall we do today?" in body_text(shown)


def test_a_general_answer_keeps_its_figures_and_is_not_called_unfinished(world, site):  # noqa: F811
    core, seen = world.open(), []
    speaks(core, {"lookups": []}, "Water boils at 100 degrees at sea level. If you are at 3,000 metres, it boils at about 90.", seen)
    _, record, shown = ask_on_home(world, core, *site, "At what temperature does water boil?")
    assert record["state"] == "completed" and [one.purpose for one in seen] == ["plan", "talk"]
    assert "3,000 metres" in body_text(shown)


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("If you're baking for eight, use 400 grams of flour.", True),
        ("A cake for eight needs 400 grams of flour.", True),
        ("Your rent is 1,150 euro.", False),
        ("Your plan is sound. Start small.", True),
    ],
)
def test_a_figure_about_the_owner_still_needs_a_source(said, shown):
    assert talk_reply(said, ["cake for the family"]) is shown


def test_the_planner_knows_what_the_owner_asked_before_but_never_what_was_answered():
    turns = (("What did the boiler cost?", "It cost 148.50 euro."),)
    prompt = build_prompt(ModelContext("And last year?", (), False, "", _CONTEXT_MINT, purpose="plan", sources=("documents",), turns=turns))
    assert "What did the boiler cost?" in prompt and "148.50" not in prompt


def test_a_ready_reply_is_only_taken_when_nothing_is_looked_up_or_done():
    said = '"reply": "Hello"'
    assert chat_plan.validate("{" + f'"lookups": [], {said}' + "}", {"mail"}, "Hi").reply == "Hello"
    assert chat_plan.validate("{" + f'"lookups": [{{"source": "mail", "query": "a"}}], {said}' + "}", {"mail"}, "Hi").reply == ""
    assert chat_plan.validate("{" + f'"lookups": [], "do": true, {said}' + "}", {"mail"}, "Hi").reply == ""


def test_a_greeting_is_answered_when_no_source_is_allowed_and_nothing_is_read_or_granted(world, site, monkeypatch):  # noqa: F811
    core, seen, searched = world.open(), [], []
    monkeypatch.setattr(core.service._d.retriever, "search", lambda *asked: searched.append(asked) or [])
    client = world.client()
    for grant in [g for g in client.consent()["grants"] if not g.get("revoked")]:
        client.withdraw(grant["grant_id"])
    before = client.consent()["grants"]
    speaks(core, {"lookups": [], "reply": "Hi! What shall we do today?"}, "", seen)
    _, record, shown = ask_on_home(world, core, *site, "Hi")
    assert record["state"] == "completed" and record["source_scope"] == [] and searched == []
    assert "Hi! What shall we do today?" in body_text(shown)
    assert client.consent()["grants"] == before
    speaks(core, {"lookups": []}, "Water boils at 100 degrees at sea level.", seen)
    _, record, shown = ask_on_home(world, core, *site, "At what temperature does water boil?")
    assert record["state"] == "completed" and searched == [] and "100 degrees" in body_text(shown)
