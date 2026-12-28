"""AUTO-01 and the reading depth: a local model names the kind of question, and a short context reads fewer passages instead of failing. Stub models only."""

from __future__ import annotations

from dataclasses import replace

import pytest
from atlas_core.gate import ModelAnswer
from atlas_core.intelligence import Signals, partial_answers
from test_auto_routing_answers import QUICK_Q, _context_for
from test_intelligence import world as gateway_world


def _naming(tmp_path, reply):
    gw, rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals()
    gw._names_kinds = True
    seen, original = [], rt.complete

    def complete(model_id, context, *rest, **more):
        seen.append((model_id, context.purpose, len(context.passages), context.facts))
        return ModelAnswer(reply) if context.purpose == "route" else original(model_id, context, *rest, **more)

    rt.complete = complete
    return gw, seen


@pytest.mark.parametrize(("reply", "expected"), [("quick", "tfb"), ("Research.", "prim"), ("I think it is long because", "prim")])
def test_a_local_model_names_the_kind_and_the_kind_picks_the_model(tmp_path, reply, expected):
    gw, seen = _naming(tmp_path, reply)
    streamed: list[str] = []
    with partial_answers(streamed.append):
        assert gw.generate(_context_for(QUICK_Q)).identity[0] == expected
    assert [row[1:] for row in seen if row[1] == "route"] == [("route", 0, ())]  # the owner's words alone: no passage and no fact
    assert streamed == [] or reply not in "".join(streamed)


def test_the_rounds_of_one_answer_ask_for_the_kind_once(tmp_path):
    gw, seen = _naming(tmp_path, "research")
    context = _context_for(QUICK_Q)
    gw.generate(context)
    gw.generate(context)
    assert [row[1] for row in seen].count("route") == 1


def test_an_explicit_model_is_never_asked_for_a_kind(tmp_path):
    gw, seen = _naming(tmp_path, "quick")
    gw._signals = lambda: Signals(choice="prim")
    assert gw.generate(_context_for(QUICK_Q)).identity[0] == "prim"
    assert "route" not in [row[1] for row in seen]


def test_a_short_context_reads_fewer_passages_and_says_so(tmp_path):
    from atlas_core.intelligence import _fitted

    base = _context_for(QUICK_Q)
    long = {**base.passages[0], "text": "x" * 5000}
    context = replace(base, passages=(long, long, long))
    small = _fitted(context, 4096)
    assert len(small.passages) == 1 and small.truncated
    assert _fitted(context, 32768) is context
