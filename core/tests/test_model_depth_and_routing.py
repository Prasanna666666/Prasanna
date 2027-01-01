"""AUTO-01 and the reading depth: a local model names the kind of question, and a short context reads fewer passages instead of failing. Stub models only."""

from __future__ import annotations

from dataclasses import replace

import pytest
from test_auto_routing_answers import QUICK_Q, _context_for
from test_intelligence import world as gateway_world

from atlas_core.gate import ModelAnswer
from atlas_core.intelligence import Signals, partial_answers


def _naming(tmp_path, reply, resident="tfb"):
    """A gateway that may name kinds, with `resident` already in memory (None: nothing loaded). Only with a fallback resident and the primary not is
    a kind worth asking for: a cold start loads the primary at once, and a resident primary already answers every kind without a swap."""
    gw, rt, sig, _ = gateway_world(tmp_path)
    if resident is not None:
        sig["s"] = Signals(choice=resident)
        gw.generate(_context_for(QUICK_Q))
        assert gw._rt.loaded() == {resident}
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


@pytest.mark.parametrize("resident", [None, "prim"])
def test_no_extra_model_call_is_spent_on_a_kind_at_a_cold_start_or_with_the_primary_resident(tmp_path, resident):
    gw, seen = _naming(tmp_path, "quick", resident)
    assert gw.generate(_context_for(QUICK_Q)).identity[0] == "prim"
    assert [row[1] for row in seen] == ["answer"]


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


@pytest.mark.parametrize(("reply", "model"), [("quick", "tfb"), ("research", "prim")])
def test_the_planner_the_specialists_and_the_writer_all_use_the_model_the_question_picked(tmp_path, reply, model):
    gw, seen = _naming(tmp_path, reply)
    context = _context_for(QUICK_Q)
    for purpose in ("plan", "specialist", "answer"):
        gw.generate(replace(context, purpose=purpose))
    assert [purpose for _, purpose, *_ in seen] == ["route", "plan", "specialist", "answer"]  # the kind is asked once
    assert {used for used, purpose, *_ in seen if purpose != "route"} == {model}


def test_a_model_nobody_used_for_a_while_leaves_memory_and_comes_back_when_asked(tmp_path):
    gw, _ = _naming(tmp_path, "quick")
    gw.generate(_context_for(QUICK_Q))
    assert not gw.release_idle() and gw._rt.loaded()  # used just now
    assert gw.release_idle(after=0.0) and not gw._rt.loaded()
    gw.generate(_context_for(QUICK_Q))
    assert gw._rt.loaded()
