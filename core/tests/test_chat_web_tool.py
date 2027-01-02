"""The chat's web_lookup loop: the model may ask for one public lookup per round when the owner's "Internet for answers" switch is on. Switch off:
the tool is not offered, no outside request is made, and a call in the reply is refused. The personal-data filter runs before any query leaves,
switch on or off. At most two lookups per answer; a plain question makes no call. All data is synthetic."""

import json
import sys

sys.path.insert(0, "tests")
from test_ask_workforce import _call
from test_planner import _run, _world

from atlas_core import chat_web_tool
from atlas_core.chat_internet import WEB_LOOKUP_TOOL, ChatInternetSwitch
from atlas_core.errors import CoreError
from atlas_core.gate import ModelAnswer
from atlas_core.mlx_runtime import build_prompt

PAGE = {
    "url": "https://synthetic.example.invalid/museum",
    "domain": "synthetic.example.invalid",
    "text": "The synthetic harbour museum opens at nine.",
    "truncated": False,
    "injection_flags": [],
    "trust": "public",
    "authority": "public",
    "retrieved_at": "2026-12-27T00:00:00Z",
    "content_hash": "0" * 64,
}


class Search:
    """A stand-in for the public-only search: it records each query and returns a synthetic page."""

    def __init__(self):
        self.queries = []

    def __call__(self, query):
        self.queries.append(query)
        return dict(PAGE)


def _switch(tmp_path, on):
    switch = ChatInternetSwitch(tmp_path / "chat-internet.json")
    switch.set(on)
    return switch


def _line(query):
    return json.dumps({"tool": "web_lookup", "args": {"query": query}})


def test_the_tool_is_described_with_one_query_argument():
    assert WEB_LOOKUP_TOOL["name"] == "web_lookup" and set(WEB_LOOKUP_TOOL["parameters"]) == {"query"}


def test_switch_off_offers_no_tool_and_makes_no_outside_request(tmp_path):
    search = Search()
    asked = []

    def ask(lines):
        asked.append(lines)
        return "never asked"

    outcome = chat_web_tool.answer(_line("harbour museum"), ask, _switch(tmp_path, False), search)
    assert search.queries == [] and asked == []  # no request, and the model is not asked again
    assert outcome.text == chat_web_tool.REFUSED_TEXT and outcome.statuses == ("off",)
    plain = chat_web_tool.answer("Hello there.", ask, _switch(tmp_path, False), search)
    assert plain.text == "Hello there." and plain.rounds == 0


def test_switch_off_prompt_does_not_mention_the_tool():
    from types import SimpleNamespace

    from atlas_core.gate import ModelContext

    assert "web_lookup" not in build_prompt(
        SimpleNamespace(question="When does the museum open?", passages=(), purpose="answer", facts=(), turns=(), web_tool=False, web=(), truncated=False)
    )  # type: ignore[arg-type]
    assert ModelContext.__dataclass_fields__["web_tool"].default is False


def test_switch_on_runs_one_lookup_and_the_model_gets_its_result(tmp_path):
    search = Search()
    seen = []

    def ask(lines):
        seen.append(lines)
        return "The harbour museum opens at nine (synthetic.example.invalid)."

    outcome = chat_web_tool.answer(_line("harbour museum"), ask, _switch(tmp_path, True), search)
    assert search.queries == ["harbour museum"]  # exactly one outside request
    assert outcome.rounds == 1 and outcome.statuses == ("searched",)
    assert "opens at nine" in seen[0][0]  # the result went back to the model
    assert outcome.text == "The harbour museum opens at nine (synthetic.example.invalid)."


def test_a_query_with_an_owner_value_is_refused_by_the_filter_switch_on_or_off(tmp_path):
    for on in (True, False):
        search = Search()
        outcome = chat_web_tool.answer(_line("Jane Example museum"), lambda lines: "x", _switch(tmp_path, on), search, personal_values=["Jane Example"])
        assert search.queries == []  # refused before any request
        assert outcome.statuses == ("forbidden",)


def test_a_query_with_digits_or_symbols_never_leaves(tmp_path):
    search = Search()
    outcome = chat_web_tool.answer(_line("ticket 12345"), lambda lines: "x", _switch(tmp_path, True), search)
    assert search.queries == [] and outcome.statuses == ("forbidden",)


def test_at_most_two_lookups_per_answer(tmp_path):
    search = Search()
    asked = []

    def ask(lines):
        asked.append(lines)
        return _line("harbour museum")  # the model keeps asking

    outcome = chat_web_tool.answer(_line("harbour museum"), ask, _switch(tmp_path, True), search)
    assert len(search.queries) == 2 and outcome.rounds == 2  # the second reply still asks: refused, never shown
    assert len(asked) == 2  # asked after each of the two lookups; the second reply still asks, so it is refused
    assert outcome.text == chat_web_tool.REFUSED_TEXT


def test_a_plain_question_makes_no_call(tmp_path):
    search = Search()
    asked = []
    outcome = chat_web_tool.answer("The rent is 412 EUR.", lambda lines: asked.append(lines) or "x", _switch(tmp_path, True), search)
    assert search.queries == [] and asked == [] and outcome.rounds == 0
    assert outcome.text == "The rent is 412 EUR."


def test_a_malformed_call_is_never_shown(tmp_path):
    search = Search()
    outcome = chat_web_tool.answer('{"tool": "web_lookup", "args": {"query": "a", "extra": 1}}', lambda lines: "x", _switch(tmp_path, True), search)
    assert search.queries == [] and outcome.text == chat_web_tool.REFUSED_TEXT


def test_an_unavailable_search_is_a_status_the_model_is_told(tmp_path):
    def down(query):
        raise CoreError("network_unavailable")

    seen = []
    outcome = chat_web_tool.answer(_line("harbour museum"), lambda lines: seen.append(lines) or "No outside fact was found.", _switch(tmp_path, True), down)
    assert outcome.statuses == ("unavailable",) and seen[0] == ("web_lookup: unavailable",)


def test_the_loop_uses_the_model_answer_after_its_lookup_in_the_draft_path(tmp_path):
    """The Core's draft: switch on, the model asks once, the result is in its context, and its answer is what the owner gets."""
    world, core, _, _ = _world(tmp_path, "not json")
    try:
        switch = _switch(tmp_path, True)
        search = Search()
        core.service._d.chat_internet = switch
        core.service._d.web_search = search
        model = core.service._model
        inner = model.generate
        contexts = []

        def generate(token, context, now):
            if context.purpose != "answer":
                return inner(token, context, now)
            contexts.append(context)
            if not context.web:
                return ModelAnswer(text=_line("harbour museum"))
            return ModelAnswer(text="The harbour museum opens at nine.")

        model.generate = generate
        record = _run(world, core)
        envelope = _call(world, core, "GET", f"/v1/tasks/{record['task_id']}/answer")[1]
        assert all(c.web_tool for c in contexts)  # offered on every draft while the switch is on
        assert search.queries == ["harbour museum"]  # one outside request
        assert contexts[-1].web and "opens at nine" in contexts[-1].web[0]
        assert envelope["answer"] == "The harbour museum opens at nine."
        saved = core.service._d.store.checkpoint(record["task_id"])[1]
        assert saved["web_calls"] == 1 and "harbour" not in str(saved["web_calls"])  # a count only
    finally:
        world.close()


def test_the_draft_path_with_switch_off_offers_nothing_and_refuses_a_call(tmp_path):
    world, core, _, _ = _world(tmp_path, "not json")
    try:
        core.service._d.chat_internet = _switch(tmp_path, False)
        search = Search()
        core.service._d.web_search = search
        model = core.service._model
        inner = model.generate
        contexts = []

        def generate(token, context, now):
            if context.purpose != "answer":
                return inner(token, context, now)
            contexts.append(context)
            return ModelAnswer(text=_line("harbour museum"))

        model.generate = generate
        record = _run(world, core)
        envelope = _call(world, core, "GET", f"/v1/tasks/{record['task_id']}/answer")[1]
        assert search.queries == [] and not any(c.web_tool for c in contexts)
        assert envelope["answer"] == chat_web_tool.REFUSED_TEXT
    finally:
        world.close()
