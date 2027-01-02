"""UC-058 / PRD-4-03: the agent-proposed check is asked through the real local model gateway (`answer_picked_text` -> `ModelGateway.generate`),
with a SCRIPTED runtime. No installed model, no network: the scripted gateway quotes lines of the passages it is given, exactly as a model would.

Covers: a closed-list choice made through the gateway sets the next check and the stop line and says `local_model`; a reply that quotes two wake
lines or an unlisted line falls back to the fixed rule and says why; a gateway that is unavailable falls back and says why; the reviewed text must be
the exact bytes asked about (a changed digest is refused)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from atlas_core.attachment_answer import answer_picked_text
from atlas_core.errors import CoreError
from atlas_core.follow_up import PLAN_QUESTION, STOPS, WAKE_DAYS, FollowUpMonitor, Preferences
from atlas_core.gate import ModelAnswer
from atlas_core.material_monitor import Evidence, Signal
from atlas_core.values import LanguageIn

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
DOC_SHA = "a" * 64
DEADLINE = date(2027, 1, 10)


class ScriptedRuntime:
    """A local model stand-in with a scripted reply. It sees only the passages it is given and quotes exact lines from them."""

    def __init__(self, choose: list[str] | None = None, fail: bool = False) -> None:
        self.choose, self.fail = choose, fail
        self.questions: list[str] = []

    def generate(self, context, *args, **kwargs) -> ModelAnswer:
        self.questions.append(context.question)
        if self.fail:
            raise CoreError("model_unavailable")
        lines = [line for passage in context.passages for line in passage["text"].splitlines()]
        wanted = self.choose if self.choose is not None else [line for line in lines if line in WAKE_DAYS or line in STOPS][:2]
        quoted = [line for line in lines if line in wanted]
        if not quoted:
            return ModelAnswer(text="No check line found.")
        passage = next(p for p in context.passages if quoted[0] in p["text"])
        citations = tuple({"evidence": passage["evidence"], "quote": line} for line in dict.fromkeys(quoted))
        return ModelAnswer(text=". ".join(quoted) + ".", citations=citations, language=LanguageIn(), identity=("scripted-local", "answer", "scripted"))


def _signal() -> Signal:
    evidence = Evidence("documents", "doc-1", DOC_SHA, "line 1", NOW.date())
    return Signal("m1", "invoice-due", 1, "documents", "Synthetic invoice", "Due soon", "Pay by the due date", (evidence,), DEADLINE)


def _monitor(tmp_path: Path, clock_now: datetime, ask) -> FollowUpMonitor:
    plan = FollowUpMonitor.build_plan("plan-1", "grant-1", Preferences(), {}, 30, "UTC", NOW + timedelta(days=90), paused=False)
    return FollowUpMonitor(
        tmp_path / "ledger.json",
        plan,
        "rule-1",
        Preferences(),
        lambda *_: True,
        lambda: True,
        dict,
        read=lambda _: None,
        clock=lambda: clock_now,
        goals=lambda: (),
        ask_model=ask,
    )


def _through_gateway(runtime: ScriptedRuntime):
    def ask(text: str, digest: str, question: str, current):
        return answer_picked_text(text, digest, question, current, runtime, lambda: NOW)

    return ask


def test_a_closed_list_choice_made_through_the_gateway_sets_the_next_check_and_the_stop_line(tmp_path):
    runtime = ScriptedRuntime(choose=["check-in-7-days", "stop-after-deadline"])
    monitor = _monitor(tmp_path, NOW, _through_gateway(runtime))
    plan = monitor._follow_plan(_signal(), NOW, True, lambda: False)

    assert runtime.questions == [PLAN_QUESTION]  # the question went to the gateway, once
    assert plan["selected_by"] == "local_model" and "fallback" not in plan
    assert plan["stop_when"] == "stop-after-deadline"
    # 7 days out, but never past the stated deadline (2027-01-10 is 15 days away, so 7 days stands)
    assert plan["next_check"] == (NOW + timedelta(days=WAKE_DAYS["check-in-7-days"])).isoformat()


def test_a_wake_that_would_sleep_through_the_deadline_is_pulled_back_to_it(tmp_path):
    runtime = ScriptedRuntime(choose=["check-in-7-days", "stop-when-resolved"])
    monitor = _monitor(tmp_path, NOW, _through_gateway(runtime))
    signal = _signal()
    near = Signal(
        signal.marker, signal.rule, signal.priority, signal.source, signal.title, signal.reason, signal.next_step, signal.evidence, date(2026, 12, 29)
    )
    plan = monitor._follow_plan(near, NOW, True, lambda: False)

    assert plan["selected_by"] == "local_model"
    assert plan["next_check"].startswith("2026-12-29")  # never sleeps through a deadline


def test_two_wake_lines_in_one_reply_are_an_invalid_choice_and_the_fixed_rule_is_named(tmp_path):
    runtime = ScriptedRuntime(choose=["check-tomorrow", "check-in-7-days", "stop-when-resolved"])
    monitor = _monitor(tmp_path, NOW, _through_gateway(runtime))
    plan = monitor._follow_plan(_signal(), NOW, True, lambda: False)

    assert plan["selected_by"] == "fixed_rule" and plan["fallback"] == "invalid_choice"
    assert plan["stop_when"] == "stop-when-resolved"
    assert plan["next_check"] == (NOW + timedelta(days=3)).isoformat()


def test_an_unavailable_gateway_falls_back_to_the_fixed_rule_and_says_so(tmp_path):
    runtime = ScriptedRuntime(fail=True)
    monitor = _monitor(tmp_path, NOW, _through_gateway(runtime))
    plan = monitor._follow_plan(_signal(), NOW, True, lambda: False)

    assert plan["selected_by"] == "fixed_rule" and plan["fallback"] == "model_unavailable"


def test_the_model_is_not_asked_when_the_owner_request_is_waiting_or_the_caller_says_not_to(tmp_path):
    runtime = ScriptedRuntime(choose=["check-tomorrow", "stop-when-resolved"])
    monitor = _monitor(tmp_path, NOW, _through_gateway(runtime))

    waiting = monitor._follow_plan(_signal(), NOW, True, lambda: True)
    not_asked = monitor._follow_plan(_signal(), NOW, False, lambda: False)

    assert runtime.questions == []  # foreground work goes first, and an unchanged wake costs no inference
    assert waiting["selected_by"] == "fixed_rule" and not_asked["selected_by"] == "fixed_rule"


def test_a_reply_whose_answer_text_does_not_verify_is_not_a_choice_and_the_fixed_rule_is_named(tmp_path):
    """The two lines run together with no sentence break are one unverified claim: the Core keeps no quote and falls back, labelled."""

    class RunTogether(ScriptedRuntime):
        def generate(self, context, *args, **kwargs):
            answer = super().generate(context, *args, **kwargs)
            return ModelAnswer(text=answer.text.rstrip(".").replace(". ", " "), citations=answer.citations, identity=answer.identity)

    runtime = RunTogether(choose=["check-tomorrow", "stop-when-resolved"])
    monitor = _monitor(tmp_path, NOW, _through_gateway(runtime))
    plan = monitor._follow_plan(_signal(), NOW, True, lambda: False)

    assert plan["selected_by"] == "fixed_rule" and plan["fallback"] == "invalid_choice"


def test_the_gateway_refuses_text_whose_bytes_are_not_the_reviewed_digest(tmp_path):
    runtime = ScriptedRuntime(choose=["check-tomorrow", "stop-when-resolved"])
    with pytest.raises(CoreError):
        answer_picked_text("Check line text", "0" * 64, PLAN_QUESTION, lambda: True, runtime, lambda: NOW)
    assert runtime.questions == []  # refused before any model call
