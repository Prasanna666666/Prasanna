"""PRD-4-06 Auto routing on the answer path: with the owner's choice at Auto (the default), the model names each question's kind (quick, research or
long) and the model is picked by that kind (quick -> the text fallback, research and long -> the primary). No keyword rule classes a question, and the
insight wording call no longer pins a kind from its source count: with no kind the default Auto chain decides. An explicit model choice in Settings
always wins; and with no eligible model the answer is refused once with a closed code, never silently. SYNTHETIC questions, documents and scripted stub models only; no real model is loaded and nothing leaves the machine."""

from __future__ import annotations

import pytest
from conftest import CORPUS, T0, grant, labels, passage
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World
from test_intelligence import world as gateway_world
from test_model_choice import OWNER_ID, _ask, _start, owner

from atlas_core.gate import ContextBuilder, ModelUnavailable, task_mode
from atlas_core.intelligence import ModelAnswer, Router, Signals
from atlas_core.mlx_runtime import MlxRuntime
from atlas_core.policy import InMemoryGrants, PolicyEngine

QUICK_Q = "What time is it in a synthetic city?"  # the model is scripted below; no wording of this text picks a model
RESEARCH_Q = "Find sources for the synthetic bridge study"
LONG_Q = "Draft a letter to the synthetic landlord about the lease"


def _context_for(question: str):
    _, token = PolicyEngine(InMemoryGrants([grant("documents")])).decide(["documents"], T0)
    return ContextBuilder(labels()).build(token, question, [passage(CORPUS[0], 0, 10)], T0)


# -- the gateway: Auto picks by kind; an explicit choice or a pinned choice wins -----------------------------------------------------------------


@pytest.mark.parametrize(("kind", "expected"), [("quick", "tfb"), ("research", "prim"), ("long", "prim")])
def test_with_auto_the_models_kind_picks_the_model(tmp_path, kind, expected):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals()  # the owner's choice: Auto (the default)
    gw._kind_picker = lambda question: kind  # the model named the kind of this question
    assert gw.generate(_context_for(QUICK_Q)).identity[0] == expected


def test_with_auto_and_no_kind_the_default_chain_decides_and_no_words_of_the_question_do(tmp_path):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals()
    for question in (QUICK_Q, RESEARCH_Q, LONG_Q):  # no picker wired: the text is not read, so the primary (first in the default chain) answers
        assert gw.generate(_context_for(question)).identity[0] == "prim"


def test_a_picker_reply_that_is_not_an_option_gives_the_default_chain(tmp_path):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals()
    gw._kind_picker = lambda question: "not a kind"  # what the Gateway receives after model_route.parse_kind refuses a reply
    assert gw.generate(_context_for(LONG_Q)).identity[0] == "prim"


def test_auto_is_the_default_choice_and_the_kind_is_the_models_choice(tmp_path):
    gw, *_ = gateway_world(tmp_path)
    assert Signals().choice == "auto" and Signals().kind is None  # the kind is set only when the model names it
    assert gw._router.route(Signals(choice="auto", kind="quick")).chain == ("tfb", "prim", "mfb")
    assert gw._router.route(Signals(choice="auto", kind="research")).chain == ("prim", "mfb", "tfb")
    assert gw._router.route(Signals(choice="auto", kind=None)).chain == ("prim", "mfb", "tfb")


def test_an_explicit_choice_in_settings_wins_over_auto_for_every_kind(tmp_path):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals(choice="prim")  # the owner picked the primary model
    assert gw.generate(_context_for(QUICK_Q)).identity[0] == "prim"  # a quick question does not move to the text fallback
    assert gw._router.route(Signals(choice="prim", kind="quick")).chain == ("prim",)  # the explicit choice is the whole chain


def test_a_choice_pinned_to_the_task_still_wins_over_the_kind(tmp_path):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals()
    with task_mode(None, choice="prim"):
        assert gw.generate(_context_for(QUICK_Q)).identity[0] == "prim"


def test_a_pinned_kind_overrides_the_text_of_the_question(tmp_path):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    sig["s"] = Signals()
    with task_mode(None, kind="quick"):  # insight wording: the caller names the kind, the question text is not read
        assert gw.generate(_context_for(LONG_Q)).identity[0] == "tfb"


def test_with_no_eligible_model_the_answer_is_refused_once_with_a_closed_code(tmp_path):
    gw, _rt, sig, _ = gateway_world(tmp_path)
    gw._router = Router([])  # no eligible model at all: nothing is imported, verified and text-capable
    sig["s"] = Signals()
    with pytest.raises(ModelUnavailable) as error:
        gw.generate(_context_for(QUICK_Q))
    assert error.value.args == ("capability_required",)  # said once, as a code; never a silent empty answer


# -- the Core: the kind reaches the router, the explicit choice wins, the insight call is routed by the same rule -----------------------------------


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, deep=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER_ID, w.owner_key.public_key(), owner=True)
    yield w
    w.close()


def _record_routes(monkeypatch):
    seen: list[tuple[Signals, tuple[str, ...]]] = []
    original = Router.route

    def route(self, signals):
        result = original(self, signals)
        seen.append((signals, result.chain))
        return result

    monkeypatch.setattr(Router, "route", route)
    return seen


def test_on_the_core_auto_routes_each_question_by_its_kind_and_an_explicit_choice_wins(world, monkeypatch):
    core = _start(world)
    seen = _record_routes(monkeypatch)
    _, answer = _ask(world, core)  # the synthetic total question, at Auto
    auto = [s for s, _ in seen if s.choice == "auto"]
    assert auto and auto[-1].kind is None  # one text model answers every kind here, so no kind is asked for and no keyword decides one
    assert answer["model"]["model_id"] == "primary-1"  # the only text model in this Core is the primary, so the default chain is it

    owner(world).set_model_choice("primary-1")
    seen.clear()
    _, chosen = _ask(world, core)
    explicit = [(s, chain) for s, chain in seen if s.choice == "primary-1"]
    assert explicit and all(chain == ("primary-1",) for _, chain in explicit)  # the owner's choice is the whole route
    assert chosen["model"]["model_id"] == "primary-1"


def test_on_the_core_an_insight_card_call_pins_no_kind_for_one_source_or_several(world, monkeypatch):
    core = _start(world)
    seen = _record_routes(monkeypatch)
    world.question("en-total")  # selects the scripted case the stub model answers with
    core.service.insight_wording(["one synthetic line"], ["documents"])  # one card, one source: no source-count rule picks a kind any more
    assert seen and seen[-1][0].kind is None and seen[-1][0].choice == "auto"


def test_research_mode_keeps_its_own_chain_under_auto(tmp_path):
    gw, *_ = gateway_world(tmp_path)  # deep approved here as if an evaluation passed (DECISIONS 8.3)
    chain = gw._router.route(Signals(mode="research", choice="auto", kind="quick")).chain
    assert chain[0] == "deep"  # the deep tier stays first in Research mode; the kind does not move the primary ahead of it


# -- the main and the quick model loaded together, so Auto switches by question without a reload ---------------------------------------------------


def _pair_world(tmp_path):
    gw, rt, sig, _ = gateway_world(tmp_path, sizes={"prim": 100, "mfb": 100, "tfb": 20})
    sig["s"] = Signals()
    rt.keeps_two = True
    return gw, rt


def _bare(question: str, purpose: str = "plan"):
    _, token = PolicyEngine(InMemoryGrants([grant("documents")])).decide(["documents"], T0)
    return ContextBuilder(labels()).build(token, question, [], T0, purpose=purpose)


def test_the_main_and_the_quick_model_are_both_loaded_at_the_start(tmp_path):
    gw, rt = _pair_world(tmp_path)
    assert gw.warm() is True and rt.loaded() == {"prim", "tfb"}


def test_auto_switches_by_question_between_the_two_loaded_models(tmp_path):
    gw, rt = _pair_world(tmp_path)
    gw.warm()
    loads = list(rt.history)
    gw._kind_picker = lambda question: "quick"
    assert gw.generate(_bare(QUICK_Q)).identity[0] == "tfb"
    gw._kind_picker = lambda question: "research"
    assert gw.generate(_bare(RESEARCH_Q)).identity[0] == "prim"
    assert rt.loaded() == {"prim", "tfb"} and rt.history == loads  # nothing was loaded or unloaded to switch


def test_the_owners_records_always_go_to_the_main_model(tmp_path):
    gw, _rt = _pair_world(tmp_path)
    gw._names_kinds = True
    gw.warm()
    assert gw.generate(_context_for(QUICK_Q)).identity[0] == "prim"  # a passage is in hand, so no kind is asked for


def test_a_quick_model_that_does_not_fit_is_not_loaded_beside_the_main_one(tmp_path, monkeypatch):
    gw, rt = _pair_world(tmp_path)
    monkeypatch.setattr("atlas_core.intelligence._physical_bytes", lambda: 100)
    gw.warm()
    assert rt.loaded() == {"prim"}


def test_the_small_model_runs_in_its_own_worker_and_unloading_one_keeps_the_other():
    class Worker:
        def __init__(self) -> None:
            self.path = None

        def load(self, path):
            self.path = path

        def unload(self):
            self.path = None

    class Verified:
        def __init__(self, model_id, role):
            self.entry = type("E", (), {"runtime": "mlx", "model_id": model_id, "role": role})
            self.root = model_id

    main, side = Worker(), Worker()
    runtime = MlxRuntime(main, side=side)
    runtime.load(Verified("big", "primary"))
    runtime.load(Verified("small", "text_fallback"))
    assert (main.path, side.path, runtime.loaded()) == ("big", "small", {"big", "small"})
    runtime.unload("small")
    assert (main.path, side.path, runtime.loaded()) == ("big", None, {"big"})


@pytest.mark.parametrize(("seconds", "expected"), [(3.0, "tfb"), (9.0, "prim")])
def test_auto_swaps_models_only_when_the_main_one_loads_back_within_five_seconds(tmp_path, seconds, expected):
    gw, rt, sig, _ = gateway_world(tmp_path, sizes={"prim": 100, "mfb": 100, "tfb": 20})
    sig["s"] = Signals()  # the two do not stay loaded together here: one at a time
    gw._names_kinds = True
    gw.warm()
    gw._load_seconds["prim"] = seconds
    complete = rt.complete

    def named(model_id, context, *a, **kw):
        return ModelAnswer("quick") if context.purpose == "route" else complete(model_id, context, *a, **kw)

    rt.complete = named
    assert gw.generate(_bare(QUICK_Q)).identity[0] == expected
