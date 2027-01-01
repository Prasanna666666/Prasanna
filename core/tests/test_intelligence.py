"""WP3.4a: routing, capability-preserving fallback, one resident model, deep tier, scheduling, degradation order. Deterministic stub runtime; no model is loaded."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import CORPUS, T0, grant, labels, passage
from test_models import RECORD_KEY, entry_dict, signed

from atlas_core.gate import ContextBuilder, GatedModel, ModelAnswer, ModelUnavailable
from atlas_core.intelligence import DegradationPlanner, Gateway, Preempted, Router, RuntimeFailure, Scheduler, Signals
from atlas_core.models import ModelRejected, ModelStore
from atlas_core.policy import InMemoryGrants, PolicyEngine


class FakeRuntime:
    def __init__(self) -> None:
        self._loaded: set[str] = set()
        self.fail: set[str] = set()
        self.history: list[tuple[str, str]] = []
        self.max_resident = 0
        self.delay = 0.0
        self.caps: list[int | None] = []  # the reply cap each answer was asked for (None: the runtime default)

    def load(self, verified) -> None:
        self.history.append(("load", verified.entry.model_id))
        self._loaded.add(verified.entry.model_id)
        self.max_resident = max(self.max_resident, len(self._loaded))

    def unload(self, model_id: str) -> None:
        self.history.append(("unload", model_id))
        self._loaded.discard(model_id)

    def loaded(self) -> frozenset[str]:
        return frozenset(self._loaded)

    def complete(self, model_id, context, max_context, should_stop=lambda: False, max_new_tokens=None):
        if self.delay:
            time.sleep(self.delay)
        if model_id in self.fail:
            raise RuntimeFailure("x")
        self.caps.append(max_new_tokens)
        return ModelAnswer(f"from {model_id}")


class Mem:
    def __init__(self, free: int) -> None:
        self.free = free

    def available_bytes(self) -> int:
        return self.free


SPECS = [
    ("prim", "primary", ["text", "image", "audio"]),
    ("tfb", "text_fallback", ["text"]),
    ("mfb", "multimodal_fallback", ["text", "image", "audio"]),
    ("deep", "deep", ["text", "image"]),
]


def world(tmp_path: Path, specs=SPECS, sizes=None, **kw):
    entries = []
    for mid, role, caps in specs:
        files = {"w.safetensors": mid.encode()}
        d = tmp_path / mid
        d.mkdir()
        (d / "w.safetensors").write_bytes(files["w.safetensors"])
        entries.append(entry_dict(mid, files, role=role, capabilities=caps, resident_bytes=(sizes or {}).get(mid, 100)))
    manifest = signed(entries)
    store = ModelStore(tmp_path, manifest, RECORD_KEY)
    for mid, *_ in specs:
        store.import_model(mid)
    rt = FakeRuntime()
    sig = {"s": Signals()}
    # the deep swap is exercised here as if a passed evaluation had approved it (DECISIONS 8.3); the default is covered below
    gw = Gateway(store, Router(manifest.entries(), deep_approved=True), rt, signals=lambda: sig["s"], **kw)
    return gw, rt, sig, store


# under Auto a quick question goes to the text fallback (PRD-4-06, test_auto_routing_answers.py); these chain tests ask a research-kind question
# so they keep testing the primary chain
SOURCED = "Find sources for the synthetic bridge study"


def context():
    _, token = PolicyEngine(InMemoryGrants([grant("documents")])).decide(["documents"], T0)
    return ContextBuilder(labels()).build(token, SOURCED, [passage(CORPUS[0], 0, 10)], T0), token


def test_default_uses_the_primary_and_the_answer_carries_its_identity(tmp_path):
    gw, _rt, _, _ = world(tmp_path)
    answer = gw.generate(context()[0])
    assert answer.text == "from prim" and answer.identity == ("prim", "primary", "stub")


def test_the_gate_remains_the_only_door_and_the_identity_survives_it(tmp_path):
    gw, *_ = world(tmp_path)
    ctx, token = context()
    assert GatedModel(gw, labels()).generate(token, ctx, T0).identity[0] == "prim"


def test_routing_ignores_the_question_text_and_is_deterministic(tmp_path):
    gw, *_ = world(tmp_path)
    r1 = gw._router.route(Signals())
    assert r1 == gw._router.route(Signals())
    assert r1.chain == ("prim", "mfb", "tfb") and r1.reason == "primary"
    assert "question" not in Signals.__dataclass_fields__


def test_research_mode_starts_on_the_primary_until_an_evaluation_approves_the_deep_tier(tmp_path):
    gw, rt, sig, _ = world(tmp_path)
    gw._router = Router(gw._router._entries.values())  # the production default: no evaluation result recorded
    sig["s"] = Signals(mode="research")
    route = gw._router.route(Signals(mode="research"))
    assert "deep" not in [gw._router._entries[m].role for m in route.chain] and route.reason == "primary"
    assert gw.generate(context()[0]).identity[0] == "prim"
    assert ("load", "deep") not in rt.history
    assert gw._router.route(Signals(mode="research", choice="deep")).chain == ("deep",)  # an explicit owner choice is still honoured


def test_research_mode_has_no_reply_cap_of_its_own(tmp_path):
    gw, rt, sig, _ = world(tmp_path)
    gw._router = Router(gw._router._entries.values())  # production default: the primary first, no deep approval
    assert gw.generate(context()[0]).identity[0] == "prim" and rt.caps == [None]
    sig["s"] = Signals(mode="research")
    answer = gw.generate(context()[0])
    assert answer.identity[0] == "prim" and rt.caps == [None, None]  # same model, no swap, no route-set cap
    assert ("load", "deep") not in rt.history


def test_research_mode_selects_the_deep_tier_and_unloads_the_primary_first(tmp_path):
    gw, rt, sig, _ = world(tmp_path)
    gw.generate(context()[0])
    sig["s"] = Signals(mode="research")
    assert gw.generate(context()[0]).identity[0] == "deep"
    assert rt.history.index(("unload", "prim")) < rt.history.index(("load", "deep"))
    assert rt.max_resident == 1


def test_never_two_models_resident_even_across_fallbacks(tmp_path):
    gw, rt, *_ = world(tmp_path)
    rt.fail = {"prim"}
    assert gw.generate(context()[0]).identity[0] == "mfb"
    assert rt.max_resident == 1 and rt.loaded() == {"mfb"}


def test_text_requests_may_fall_back_to_the_text_model_but_image_requests_never_do(tmp_path):
    gw, rt, sig, _ = world(tmp_path)
    rt.fail = {"prim", "mfb"}
    assert gw.generate(context()[0]).identity[0] == "tfb"
    sig["s"] = Signals(needs=frozenset({"text", "image"}))
    before = len(rt.history)
    with pytest.raises(ModelUnavailable):  # the only remaining image-capable models failed: never drop the image, never go remote
        gw.generate(context()[0])
    assert ("load", "tfb") not in rt.history[before:]


def test_a_request_needing_a_capability_nobody_has_is_unavailable_not_degraded(tmp_path):
    gw, *_ = world(tmp_path, specs=[("prim", "primary", ["text"])])
    gw._signals = lambda: Signals(needs=frozenset({"text", "audio"}))
    with pytest.raises(ModelUnavailable, match="capability_required"):
        gw.generate(context()[0])


def test_an_unknown_mode_or_priority_is_refused(tmp_path):
    gw, *_ = world(tmp_path)
    for s in (Signals(mode="turbo"), Signals(priority="vip")):
        with pytest.raises(ModelUnavailable):
            gw._router.route(s)


def test_a_model_not_imported_or_tampered_never_loads_and_the_chain_moves_on(tmp_path):
    gw, rt, _, _ = world(tmp_path)
    p = tmp_path / "prim" / "w.safetensors"
    p.chmod(0o644)
    p.write_bytes(b"EVIL")
    assert gw.generate(context()[0]).identity[0] == "mfb"
    assert ("load", "prim") not in rt.history


def test_all_models_failing_is_model_unavailable(tmp_path):
    gw, rt, *_ = world(tmp_path)
    rt.fail = {"prim", "mfb", "tfb"}
    with pytest.raises(ModelUnavailable, match="no_model"):
        gw.generate(context()[0])


def test_a_swap_between_verify_and_use_unloads_and_refuses(tmp_path):
    gw, rt, _, _ = world(tmp_path)
    gw.generate(context()[0])
    p = tmp_path / "prim" / "w.safetensors"
    p.chmod(0o644)
    p.write_bytes(b"SWAPPED")
    answer = gw.generate(context()[0])  # the loaded primary no longer matches: unloaded, and the chain continues
    assert answer.identity[0] != "prim" and "prim" not in rt.loaded()


def test_not_enough_memory_skips_the_model_never_swaps(tmp_path):
    gw, rt, *_ = world(tmp_path, memory=Mem(50))
    with pytest.raises(ModelUnavailable):
        gw.generate(context()[0])
    assert rt.loaded() == frozenset() and not any(h[0] == "load" for h in rt.history)


def test_concurrency_is_capped_at_two_with_one_interactive_and_one_background(tmp_path):
    s = Scheduler()
    assert s.acquire("interactive") and s.acquire("background")
    assert not s.acquire("interactive", timeout=0.05) and not s.acquire("background", timeout=0.05)
    s.release("background")
    assert s.acquire("background") and s.peak == 2


def test_a_waiting_interactive_request_holds_back_new_background_work(tmp_path):
    s = Scheduler()
    assert s.acquire("interactive") and s.acquire("background")  # both slots busy
    started: list[str] = []

    def waiter(kind: str) -> None:
        if s.acquire(kind, timeout=3):
            started.append(kind)

    c = threading.Thread(target=waiter, args=("interactive",))
    c.start()
    time.sleep(0.05)
    s.release("background")  # a slot frees up: the waiting interactive request is ahead of any new background request
    d = threading.Thread(target=waiter, args=("background",))
    d.start()
    time.sleep(0.1)
    assert started == []  # background must not take the slot while an interactive request waits
    s.release("interactive")
    s.release("interactive")  # A finishes: C (waiting longer, and interactive) starts, then D
    c.join(2)
    d.join(2)
    assert started == ["interactive", "background"]  # the waiting interactive request went first


def test_a_released_slot_after_a_failure_is_not_leaked(tmp_path):
    gw, rt, *_ = world(tmp_path)
    rt.fail = {"prim", "mfb", "tfb"}
    for _ in range(3):
        with pytest.raises(ModelUnavailable):
            gw.generate(context()[0])
    assert gw._sched.acquire("interactive", timeout=0.1)


def test_degradation_follows_the_recorded_order_and_resets_when_pressure_ends():
    p = DegradationPlanner()
    steps = [p.next_step(1).action for _ in range(8)]
    assert steps[:6] == ["stop_background", "evict_caches", "pause_background", "shrink_context", "reduced_profile", "refuse"] and steps[6:] == [
        "refuse",
        "refuse",
    ]
    assert p.next_step(0).action == "none" and p.next_step(1).action == "stop_background"
    assert "swap" not in str(steps) and "cloud" not in str(steps)


def test_gateway_never_opens_a_network_connection(tmp_path, monkeypatch):
    import socket

    def boom(*a, **k):
        raise AssertionError("network")

    monkeypatch.setattr(socket.socket, "connect", boom)
    gw, *_ = world(tmp_path)
    assert gw.generate(context()[0]).text == "from prim"


def test_rejection_reasons_are_codes_not_paths(tmp_path):
    _, _, _, store = world(tmp_path)
    p = tmp_path / "tfb" / "w.safetensors"
    p.chmod(0o644)
    p.write_bytes(b"x")
    with pytest.raises(ModelRejected) as e:
        store.import_model("tfb")
    assert str(tmp_path) not in str(e.value) and e.value.reason == "digest_mismatch"


class Shrinking:
    """Free memory that grows by one step each time the gateway takes a degradation action."""

    def __init__(self, free: int, gain: int) -> None:
        self.free, self.gain, self.log = free, gain, []

    def available_bytes(self) -> int:
        return self.free

    def freed(self, action: str) -> None:
        self.log.append(action)
        self.free += self.gain


def test_memory_pressure_follows_the_recorded_order_and_stops_as_soon_as_the_model_fits(tmp_path):
    mem = Shrinking(0, 40)  # the primary needs 100: three actions free enough
    gw, *_ = world(tmp_path, memory=mem, evict=lambda: mem.freed("evict_caches"))
    gw._memory = mem
    real_next = gw._planner.next_step

    def next_step(missing):
        step = real_next(missing)
        if step.action != "evict_caches":
            mem.freed(step.action)
        return step

    gw._planner.next_step = next_step
    assert gw.generate(context()[0]).identity[0] == "prim"
    assert mem.log == ["stop_background", "evict_caches", "pause_background"] and gw.background_held is False and gw.context_tokens == 32768


def test_when_nothing_frees_enough_the_next_smaller_model_is_tried_then_the_request_is_refused(tmp_path):
    class Fixed:
        def available_bytes(self):
            return 50  # every model in this world needs 100

    gw, rt, *_ = world(tmp_path, memory=Fixed())
    with pytest.raises(ModelUnavailable):
        gw.generate(context()[0])
    assert (
        gw.context_tokens < 32768 and gw.background_held is True and rt.loaded() == frozenset()
    )  # shrunk, background held, nothing loaded; never swapped, never remote
    bg = Signals(priority="background")
    gw._signals = lambda: bg
    with pytest.raises(ModelUnavailable, match="held"):
        gw.generate(context()[0])


def test_a_model_is_never_unloaded_while_another_request_is_using_it(tmp_path):
    gw, rt, *_ = world(tmp_path)
    inside, release, order = threading.Event(), threading.Event(), []
    real = rt.complete

    def slow(model_id, ctx, n, should_stop=lambda: False, max_new_tokens=None):
        order.append(("start", model_id))
        if model_id == "prim":
            inside.set()
            release.wait(5)
        order.append(("end", model_id))
        return real(model_id, ctx, n)

    rt.complete = slow
    first = threading.Thread(target=lambda: gw.generate(context()[0]))
    first.start()
    assert inside.wait(5)
    results = {}

    def deep():
        gw._signals = lambda: Signals(mode="research", priority="background")
        results["x"] = gw.generate(context()[0]).identity[0]

    second = threading.Thread(target=deep)
    second.start()
    time.sleep(0.2)
    assert ("unload", "prim") not in rt.history and rt.max_resident == 1  # the deep model waits for the primary's inference to finish
    release.set()
    first.join(5)
    second.join(5)
    assert results["x"] == "deep" and order.index(("end", "prim")) < order.index(("start", "deep")) and rt.max_resident == 1


def routed_events(lines):
    import json as _json

    return [_json.loads(x) for x in lines if '"model.routed"' in x]


def test_every_answer_logs_one_content_free_routing_event_with_a_closed_reason(tmp_path):
    from atlas_core import contracts
    from atlas_core.events import SafeLog

    lines: list[str] = []
    gw, rt, sig, _ = world(tmp_path)
    gw._log = SafeLog(lines.append)
    gw.generate(context()[0])  # the primary
    rt.fail = {"prim"}
    gw.generate(context()[0])  # a fallback after the primary failed
    sig["s"] = Signals(mode="research")
    rt.fail = set()
    gw.generate(context()[0])  # the deep tier
    rt.fail = {"deep", "prim", "mfb", "tfb"}
    with pytest.raises(ModelUnavailable):
        gw.generate(context()[0])
    events = routed_events(lines)
    assert [(e.get("model_id"), e["reason_code"]) for e in events] == [
        ("prim", "primary_model"),
        ("mfb", "fallback_model"),
        ("deep", "deep_model"),
        (None, "model_refused"),
    ]
    for e in events:
        contracts.validate("SafeEvent", e, "1.1")
    assert "from prim" not in "".join(lines) and "question" not in "".join(lines)


def test_a_memory_driven_fallback_is_logged_as_such(tmp_path):
    from atlas_core.events import SafeLog

    class Tight:
        def available_bytes(self):
            return 200  # the primary needs 500 and nothing the gateway can do frees more; the next model needs 100

    lines: list[str] = []
    gw, *_ = world(tmp_path, sizes={"prim": 500}, memory=Tight())
    gw._log = SafeLog(lines.append)
    assert gw.generate(context()[0]).identity[0] == "mfb"
    assert [e["reason_code"] for e in routed_events(lines)] == ["memory_fallback"]
    assert gw.context_tokens == 32768 and gw.background_held is False  # relieved once a model fitted


# ---- blocker 2 (review 6011238976): yielding and bounded waits are operational ------------------------------------------------------------------------------------------
class Stoppable(FakeRuntime):
    """An inference that runs for a long time and polls `should_stop` between pieces of output, like a streaming engine."""

    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.stopped_early: list[str] = []
        self.finished: list[str] = []

    def complete(self, model_id, context, max_context, should_stop=lambda: False, max_new_tokens=None):
        if model_id == "prim" and getattr(threading.current_thread(), "slow", False):
            self.started.set()
            for _ in range(150):  # up to 3 s if nobody stops it
                if should_stop():
                    self.stopped_early.append(model_id)
                    from atlas_core.intelligence import Preempted

                    raise Preempted
                time.sleep(0.02)
        self.finished.append(model_id)
        return ModelAnswer(f"from {model_id}")


def _world_with(tmp_path, runtime):
    gw, *_ = world(tmp_path)
    gw._rt = runtime
    return gw


def test_an_interactive_request_that_needs_another_model_stops_a_running_background_inference_and_does_not_wait_for_it(tmp_path):
    rt = Stoppable()
    gw = _world_with(tmp_path, rt)
    mode = threading.local()
    gw._signals = lambda: Signals(mode=mode.mode, priority=mode.priority)
    errors: list[str] = []

    def background():
        threading.current_thread().slow = True
        mode.mode, mode.priority = "default", "background"
        try:
            gw.generate(context()[0])
        except ModelUnavailable as e:
            errors.append(str(e))

    thread = threading.Thread(target=background)
    thread.start()
    assert rt.started.wait(5)
    mode.mode, mode.priority = "research", "interactive"  # the deep model: a different one, so the primary must stop
    began = time.monotonic()
    answer = gw.generate(context()[0])
    elapsed = time.monotonic() - began
    thread.join(5)
    assert answer.identity[0] == "deep" and elapsed < 2.0  # far less than the 10 s the background job would take on its own
    assert errors == ["preempted"] and rt.stopped_early == ["prim"] and rt.max_resident == 1


def test_a_background_inference_stops_when_memory_pressure_holds_background_work(tmp_path):
    rt = Stoppable()
    gw = _world_with(tmp_path, rt)
    gw._signals = lambda: Signals(priority="background")
    errors: list[str] = []

    def background():
        threading.current_thread().slow = True
        try:
            gw.generate(context()[0])
        except ModelUnavailable as e:
            errors.append(str(e))

    thread = threading.Thread(target=background)
    thread.start()
    assert rt.started.wait(5)
    gw.background_held = True  # what the degradation steps stop_background and pause_background do
    thread.join(5)
    assert errors == ["preempted"] and rt.stopped_early == ["prim"]


def test_an_interactive_request_on_the_same_model_runs_alongside_a_background_one_without_stopping_it(tmp_path):
    rt = Stoppable()
    gw = _world_with(tmp_path, rt)
    mode = threading.local()
    gw._signals = lambda: Signals(priority=mode.priority)
    done: list[str] = []
    failures: list[str] = []

    def background():
        threading.current_thread().slow = True
        mode.priority = "background"
        try:
            done.append(gw.generate(context()[0]).identity[0])
        except Exception as error:  # surfaced in the assertion below, not lost in a thread
            failures.append(f"{type(error).__name__}: {error}")

    thread = threading.Thread(target=background)
    thread.start()
    assert rt.started.wait(5)
    mode.priority = "interactive"
    assert gw.generate(context()[0]).identity[0] == "prim"  # the same primary: no switch, no stop
    thread.join(30)
    assert not thread.is_alive(), "the background inference did not finish"
    assert failures == [] and done == ["prim"] and rt.stopped_early == []


def test_a_request_that_must_wait_for_another_model_waits_a_bounded_time_then_is_refused_as_busy(tmp_path):
    rt = Stoppable()
    gw = _world_with(tmp_path, rt)
    gw.SWITCH_WAIT_SECONDS = 0.3
    mode = threading.local()
    gw._signals = lambda: Signals(mode=mode.mode, priority=mode.priority)
    stop = threading.Event()
    real = rt.complete

    def holding(model_id, ctx, n, should_stop=lambda: False):
        if model_id == "prim":
            rt.started.set()
            stop.wait(5)  # an interactive inference never yields, so only the bound can end the other request's wait
        return real(model_id, ctx, n, should_stop)

    rt.complete = holding

    def interactive():
        mode.mode, mode.priority = "default", "interactive"
        gw.generate(context()[0])

    first = threading.Thread(target=interactive)
    first.start()
    assert rt.started.wait(5)
    mode.mode, mode.priority = "research", "background"  # a background request that needs the deep model while the interactive primary is busy
    began = time.monotonic()
    with pytest.raises(ModelUnavailable, match="busy"):
        gw.generate(context()[0])
    assert 0.25 < time.monotonic() - began < 3
    stop.set()
    first.join(5)


def test_shrinking_the_context_lowers_the_memory_the_load_needs_and_the_smaller_context_is_what_runs(tmp_path):
    class Mem:
        def available_bytes(self):
            return 20_000

    seen: list[int] = []
    gw, rt, *_ = world(tmp_path, memory=Mem(), kv_bytes_per_token=1)  # weights 100 + 32768 tokens > 20000; 16384 + 100 fits
    real = rt.complete
    rt.complete = lambda model_id, ctx, n, should_stop=lambda: False: (seen.append(n), real(model_id, ctx, n, should_stop))[1]
    assert gw.generate(context()[0]).identity[0] == "prim"
    assert gw.context_tokens == 16384 and seen == [16384] and gw.background_held is False


@pytest.mark.parametrize("phase", ["load", "failed_primary", "successful_primary"])
def test_policy_is_checked_after_load_before_fallback_and_before_returning(tmp_path, monkeypatch, phase):
    from atlas_core.policy import PermissionRevoked

    gw, runtime, _, _ = world(tmp_path)
    owner_grant = grant("documents")
    policy = PolicyEngine(InMemoryGrants([owner_grant]))
    _, permit = policy.decide(["documents"], T0)
    assert permit is not None
    ctx = ContextBuilder(labels()).build(permit, SOURCED, [passage(CORPUS[0], 0, 10)], T0)
    original_load = runtime.load
    completed = []

    def load(verified):
        original_load(verified)
        if phase == "load":
            owner_grant["revoked"] = True

    def complete(model_id, context, max_context, should_stop, max_new_tokens=None):
        completed.append(model_id)
        owner_grant["revoked"] = True
        if phase == "failed_primary":
            raise RuntimeFailure("memory")
        return ModelAnswer("This result must never reach the caller.")

    monkeypatch.setattr(runtime, "load", load)
    monkeypatch.setattr(runtime, "complete", complete)
    with pytest.raises(PermissionRevoked):
        GatedModel(gw, labels(), policy).generate(permit, ctx, T0)
    assert runtime.history == [("load", "prim")]
    assert completed == ([] if phase == "load" else ["prim"])


def test_approved_fallback_as_first_available_model_is_not_reported_as_primary(tmp_path):
    gateway, runtime, _, _ = world(tmp_path, specs=[("tfb", "text_fallback", ["text"])])

    def model_claims_wrong_route(_model_id, _context, _max_context, _should_stop):
        return ModelAnswer("Synthetic answer", route_reason="deep_model")

    runtime.complete = model_claims_wrong_route
    ctx, token = context()
    answer = GatedModel(gateway, labels()).generate(token, ctx, T0)
    assert answer.identity == ("tfb", "text_fallback", "stub")
    assert answer.route_reason == "fallback_model"


def test_foreground_model_stops_at_its_policy_lease_when_a_source_is_revoked(tmp_path):
    from atlas_core.policy import PermissionRevoked

    gateway, runtime, _, _ = world(tmp_path)
    owner_grant = grant("documents")
    policy = PolicyEngine(InMemoryGrants([owner_grant]))
    _, token = policy.decide(["documents"], T0)
    assert token is not None
    ctx = ContextBuilder(labels()).build(token, SOURCED, [passage(CORPUS[0], 0, 10)], T0)

    def complete(_model_id, _context, _max_context, should_stop, max_new_tokens=None):
        owner_grant["revoked"] = True
        assert should_stop() is True
        raise Preempted

    runtime.complete = complete
    with pytest.raises(PermissionRevoked):
        GatedModel(gateway, labels(), policy).generate(token, ctx, T0)
    assert runtime.history == [("load", "prim")]


def test_gate_rechecks_egress_even_if_the_gateway_does_not_run_the_model_callback():
    from atlas_core.policy import PermissionRevoked

    owner_grant = grant("documents")
    policy = PolicyEngine(InMemoryGrants([owner_grant]))
    _, token = policy.decide(["documents"], T0)
    assert token is not None
    ctx = ContextBuilder(labels()).build(token, SOURCED, [passage(CORPUS[0], 0, 10)], T0)

    class AlternateGateway:
        def generate(self, _context):
            owner_grant["revoked"] = True
            return ModelAnswer("A local result from a revoked file must not be delivered.")

    with pytest.raises(PermissionRevoked):
        GatedModel(AlternateGateway(), labels(), policy).generate(token, ctx, T0)


def test_a_switch_hands_the_same_context_to_the_fallback_model(tmp_path):
    # UC-L09: a model switch keeps the context (and the evidence in it) and every attempt goes through the same gateway.
    gw, rt, _, _ = world(tmp_path)
    rt.fail = {"prim"}
    seen = []
    original = rt.complete

    def spy(model_id, ctx, max_context, should_stop=lambda: False):
        seen.append((model_id, ctx))
        return original(model_id, ctx, max_context, should_stop)

    rt.complete = spy
    ctx = context()[0]
    answer = gw.generate(ctx)
    assert len(seen) >= 2 and seen[0][0] == "prim"
    assert all(sent == ctx for _, sent in seen)
    assert answer.identity[0] != "prim"


def test_the_answer_names_the_manifest_revision_that_ran_as_its_version(tmp_path):
    gw, *_ = world(tmp_path)  # entry_dict pins upstream_revision "r1"
    answer = gw.generate(context()[0])
    assert answer.identity[0] == "prim" and answer.version == "r1"


def test_a_manifest_revision_outside_the_closed_form_is_not_named_and_nothing_is_trimmed(tmp_path):
    (tmp_path / "prim").mkdir()
    (tmp_path / "prim" / "w.safetensors").write_bytes(b"prim")
    manifest = signed(
        [entry_dict("prim", {"w.safetensors": b"prim"}, role="primary", capabilities=["text", "image", "audio"], upstream_revision="/private/weights")]
    )
    store = ModelStore(tmp_path, manifest, RECORD_KEY)
    store.import_model("prim")
    gw = Gateway(store, Router(manifest.entries()), FakeRuntime(), signals=Signals)
    answer = gw.generate(context()[0])
    assert answer.identity[0] == "prim" and answer.version is None


def test_a_slow_model_load_does_not_hold_the_host_pressure_update(tmp_path, monkeypatch):
    """F4: the model load ran while the scheduler condition was held, so set_host_background_hold waited for the whole load. The load now runs without the lock; the host-pressure update returns while the load is still open."""
    gw, rt, *_ = world(tmp_path)
    loading, release = threading.Event(), threading.Event()
    real_load = rt.load

    def slow_load(verified):
        loading.set()
        release.wait(10)  # the load stays open until the test lets it finish
        real_load(verified)

    monkeypatch.setattr(rt, "load", slow_load)
    worker = threading.Thread(target=lambda: gw.generate(context()[0]), daemon=True)
    worker.start()
    try:
        assert loading.wait(5)
        updated = threading.Event()
        threading.Thread(target=lambda: (gw.set_host_background_hold(True), updated.set()), daemon=True).start()
        assert updated.wait(2), "set_host_background_hold waited for the model load"
    finally:
        release.set()
        worker.join(10)


def test_named_route_cache_survives_interleaved_questions_without_retaining_text(tmp_path, monkeypatch):
    gw, _, sig, _ = world(tmp_path, names_kinds=True)
    sig["s"] = Signals(choice="tfb")
    gw.generate(context()[0])  # a fallback is already resident; only now can classification avoid a swap
    sig["s"] = Signals()
    calls = []

    def classify(_route, ctx, _background):
        calls.append(ctx.question)
        return ModelAnswer("quick")

    monkeypatch.setattr(gw, "_run", classify)
    first, _ = context()
    second = replace(first, question="A synthetic follow-up", permit_id="another-task")
    assert gw._named_kind(first, Signals()) == "quick"
    assert gw._named_kind(second, Signals()) == "quick"
    assert gw._named_kind(first, Signals()) == "quick"
    assert calls == [first.question, second.question]
    assert first.question not in repr(tuple(gw._named.keys()))
    assert "A synthetic follow-up" not in repr(tuple(gw._named.keys()))


def test_route_classifier_receives_prior_questions_but_not_prior_answers(tmp_path, monkeypatch):
    gw, _, sig, _ = world(tmp_path, names_kinds=True)
    sig["s"] = Signals(choice="tfb")
    gw.generate(context()[0])
    sig["s"] = Signals()
    ctx, _ = context()
    ctx = replace(ctx, turns=(("What did the boiler repair cost?", "It cost 148.50 euros."),))
    seen = []

    def classify(_route, route_context, _background):
        seen.append(route_context)
        return ModelAnswer("research")

    monkeypatch.setattr(gw, "_run", classify)
    assert gw._named_kind(ctx, Signals()) == "research"
    assert len(seen) == 1
    assert seen[0].turns == (("What did the boiler repair cost?", ""),)
    assert "148.50" not in repr(seen[0].turns)


def test_unusable_route_classification_is_not_cached(tmp_path, monkeypatch):
    gw, _, sig, _ = world(tmp_path, names_kinds=True)
    sig["s"] = Signals(choice="tfb")
    gw.generate(context()[0])
    sig["s"] = Signals()
    replies = iter(("not a kind", "research"))
    calls = []

    def classify(_route, _context, _background):
        calls.append(True)
        return ModelAnswer(next(replies))

    monkeypatch.setattr(gw, "_run", classify)
    ctx, _ = context()
    assert gw._named_kind(ctx, Signals()) is None
    assert gw._named_kind(ctx, Signals()) == "research"
    assert len(calls) == 2


def test_cold_start_skips_separate_route_inference_and_loads_no_temporary_model(tmp_path):
    gw, runtime, *_ = world(tmp_path, names_kinds=True)
    ctx, _ = context()
    assert gw._named_kind(ctx, Signals()) is None
    assert runtime.loaded() == frozenset()


def test_route_cache_distinguishes_same_follow_up_with_different_prior_questions(tmp_path, monkeypatch):
    gw, _, sig, _ = world(tmp_path, names_kinds=True)
    sig["s"] = Signals(choice="tfb")
    gw.generate(context()[0])
    sig["s"] = Signals()
    replies = iter(("research", "quick"))
    calls = []

    def classify(_route, route_context, _background):
        calls.append(route_context.turns)
        return ModelAnswer(next(replies))

    monkeypatch.setattr(gw, "_run", classify)
    first, _ = context()
    first = replace(first, question="And last year?", turns=(("What did the boiler repair cost?", ""),))
    second = replace(first, turns=(("What did the rent cost?", ""),))
    assert gw._named_kind(first, Signals()) == "research"
    assert gw._named_kind(second, Signals()) == "quick"
    assert calls == [
        (("What did the boiler repair cost?", ""),),
        (("What did the rent cost?", ""),),
    ]


def test_primary_resident_skips_classifier_inference_for_every_question_kind(tmp_path, monkeypatch):
    gw, runtime, *_ = world(tmp_path, names_kinds=True)
    ctx, _ = context()
    gw.generate(ctx)  # cold start loads the primary directly
    assert "prim" in runtime.loaded()
    calls = []
    monkeypatch.setattr(gw, "_run", lambda *args: calls.append(args))
    assert gw._named_kind(ctx, Signals()) is None
    assert calls == []


def test_warming_loads_the_first_choice_once_and_leaves_it_free(tmp_path):
    gateway, runtime, *_ = world(tmp_path)
    assert gateway.warm() and gateway.warm()
    assert len(runtime.loaded()) == 1 and not any(gateway._active.values())
    assert gateway.release_idle(after=0) and not runtime.loaded()
