"""G-021 / PRD §10: owner-authorised Finance and Health answers reach the model only through the gate, under a current grant for that domain."""

from datetime import UTC, datetime

import pytest

from atlas_core.domain_answer import answer_domain_question
from atlas_core.errors import CoreError
from atlas_core.gate import ModelAnswer
from atlas_core.values import LanguageIn

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
FINANCE_LINES = ["2026-12-03 Synthetic grocer 42.10 EUR", "2026-12-05 Synthetic rent 900.00 EUR"]


class Model:
    """A synthetic local model: quotes the first passage it is given, or runs a supplied hook first."""

    def __init__(self, hook=None, text=None):
        self.calls = 0
        self.hook = hook
        self.text = text

    def generate(self, context):
        self.calls += 1
        if self.hook is not None:
            self.hook(context)
        context.revalidate()
        (cited,) = context.passages[:1]
        text = self.text if self.text is not None else cited["text"]
        return ModelAnswer(text, ({"evidence": cited["evidence"], "quote": cited["text"]},), LanguageIn(detected="en", requested="en", confidence=0.9))


def clock():
    return NOW


def test_granted_finance_question_is_answered_with_a_checked_citation():
    grants = {"finance": "finance-1"}
    model = Model()
    envelope = answer_domain_question("finance", FINANCE_LINES, "What was the rent?", grants.get, model, clock)
    assert model.calls == 1
    assert envelope["citations"], envelope
    assert all(c["evidence"]["source_type"] == "finance" for c in envelope["citations"])


def test_no_finance_grant_means_source_denied_and_the_model_is_never_called():
    model = Model()
    with pytest.raises(CoreError) as refused:
        answer_domain_question("finance", FINANCE_LINES, "What was the rent?", {}.get, model, clock)
    assert refused.value.args[0] == "source_denied"
    assert model.calls == 0


def test_a_health_grant_never_opens_finance():
    grants = {"health": "health-1"}
    model = Model()
    with pytest.raises(CoreError) as refused:
        answer_domain_question("finance", FINANCE_LINES, "What was the rent?", grants.get, model, clock)
    assert refused.value.args[0] == "source_denied"
    assert model.calls == 0


def test_a_grant_revoked_while_the_model_runs_stops_the_answer():
    grants = {"finance": "finance-1"}

    def revoke(context):
        grants.pop("finance")

    model = Model(hook=revoke)
    with pytest.raises(CoreError) as refused:
        answer_domain_question("finance", FINANCE_LINES, "What was the rent?", grants.get, model, clock)
    assert refused.value.args[0] == "source_denied"


def test_a_claim_the_sources_do_not_support_is_withheld():
    grants = {"health": "health-1"}
    model = Model(text="Your resting heart rate was 41 bpm last week.")
    lines = ["2026-12-10 Synthetic resting heart rate 58 bpm"]
    envelope = answer_domain_question("health", lines, "What was my resting heart rate?", grants.get, model, clock)
    assert "41 bpm" not in envelope["answer"]


def test_unknown_or_non_restricted_domain_is_refused_before_any_model_call():
    model = Model()
    with pytest.raises(CoreError) as refused:
        answer_domain_question("documents", FINANCE_LINES, "What was the rent?", {"documents": "d"}.get, model, clock)
    assert refused.value.args[0] == "invalid_request"
    assert model.calls == 0


def test_lines_beyond_the_answer_window_are_disclosed_as_truncated_not_silently_dropped():
    lines = [f"2026-12-{(n % 28) + 1:02d} Synthetic item {n} 1.00 EUR" for n in range(230)]
    envelope = answer_domain_question("finance", lines, "What was the rent?", {"finance": "finance-1"}.get, Model(), clock)
    assert "context_truncated" in envelope["limitations"]


def test_a_very_long_line_is_disclosed_as_truncated_too():
    envelope = answer_domain_question("finance", ["2026-12-03 " + "x" * 600], "What was the rent?", {"finance": "finance-1"}.get, Model(), clock)
    assert "context_truncated" in envelope["limitations"]
