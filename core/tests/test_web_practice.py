"""UC-064: two synthetic rehearsals on the website over a real Core with a scripted model: the owner's change reaches the next round, the notes
quote the permitted source and can be edited, and nothing is sent."""

from __future__ import annotations

import contextlib
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_practice_web as practice
from test_memory import MemoryWorld

from atlas_core.errors import CoreError
from atlas_core.gate import ModelAnswer

SCENARIOS = {
    "interview": ("get the data engineer role", "role.txt", "The data engineer role asks for five years of SQL.", "five years of SQL"),
    "negotiation": ("lower the rent increase", "rent.txt", "The rent increase letter proposes 4 percent from March.", "4 percent"),
}


def finish(core, link, state):
    task_id = state.session.rounds[-1].task_id
    with contextlib.suppress(CoreError):  # the started Core's own worker may already have taken this task
        core.service.run(task_id)
    for _ in range(300):
        if link.task(task_id, "")["state"] in ("completed", "partially_completed", "failed"):
            break
        time.sleep(0.05)
    return practice.page(state, link).decode()


@pytest.mark.parametrize("kind", SCENARIOS)
def test_a_change_the_owner_asks_for_shapes_the_next_round_and_the_notes_quote_the_source(tmp_path, kind):
    goal, name, text, quote = SCENARIOS[kind]
    world = MemoryWorld(tmp_path)
    (world.docs / name).write_text(text, encoding="utf-8")
    world.runtime.current = kind
    world.runtime.scripts[kind] = {"mode": "honest_all", "lang": "en", "answer": "Why should we agree?", "quotes": [quote]}
    core = world.build()
    model = core.service._model
    original, asked = model.generate, []

    def generate(token, context, now):
        if context.purpose == "plan":
            return ModelAnswer(text='{"lookups": [{"source": "documents", "query": "' + quote + '"}]}')
        asked.append(context.question)
        answer = original(token, context, now)
        words = "Harder question: give me one number." if "Change this round: be tougher" in context.question else "Why should we agree?"
        return type(answer)(text=words, citations=answer.citations, language=answer.language)

    model.generate = generate
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        world.enable(core, "documents")
        world.wait_indexed(core)
        state = practice.Practice()
        assert "Start practice" in practice.page(state, link).decode()
        practice.handle("/practice/start", {"kind": kind, "goal": goal}, state, link)
        page = finish(core, link, state)
        assert "Why should we agree?" in page and quote in page and "suggestions and not facts" in page and "Next round" in page
        practice.handle("/practice/next", {"reply": "I have the experience", "change": "be tougher"}, state, link)
        page = finish(core, link, state)
        assert "Harder question: give me one number." in page and "Round 2" in page and "Why should we agree?" in page
        assert goal in asked[-1] and "My reply: I have the experience." in asked[-1]
        assert "Facts quoted from your sources:" in page and f"- documents: {quote}" in page and "- be tougher" in page and "not facts):" in page
        page = practice.handle("/practice/notes", {"notes": "My own plan"}, state, link).decode()
        assert "Notes kept." in page and ">My own plan</textarea>" in page
        page = practice.handle("/practice/end", {}, state, link).decode()
        assert state.session is None and "My own plan" not in page
        assert not world.sent  # no contact with anyone
    finally:
        world.close()


def test_long_or_empty_input_starts_nothing():
    posts: list[str] = []

    class Link:
        def post(self, path, body):
            posts.append(path)

    state = practice.Practice()
    assert "Not started" in practice.handle("/practice/start", {"kind": "interview", "goal": "x" * 121}, state, Link()).decode()
    assert "no practice running" in practice.handle("/practice/next", {"reply": "hi"}, state, Link()).decode()
    assert not posts and state.session is None
    assert "not connected" in practice.page(state, None).decode()
    session = practice.Session("conversation", "g" * practice.GOAL_LIMIT, [practice.Round("t" * 8)])
    assert len(practice.question(session, "r" * practice.REPLY_LIMIT, "c" * practice.CHANGE_LIMIT)) <= 500
