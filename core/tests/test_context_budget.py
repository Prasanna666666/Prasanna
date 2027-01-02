"""A question about several sources keeps every source in view when the passages do not all fit. Synthetic data only."""

from atlas_core.ask_workforce import thinkers
from atlas_core.gate import _within_budget


def _passage(source, number, size=10):
    return {"evidence": {"source_type": source, "n": number}, "text": "x" * size}


def test_a_long_source_never_pushes_another_source_out():
    passages = [*(_passage("documents", n) for n in range(10)), _passage("finance", 0), _passage("notes", 0)]
    kept = _within_budget(passages, 40)
    assert [p["evidence"]["source_type"] for p in kept] == ["documents", "documents", "finance", "notes"]


def test_everything_that_fits_is_kept_in_its_order():
    passages = [_passage("notes", 0), _passage("documents", 0), _passage("notes", 1)]
    assert _within_budget(passages, 1000) == passages


def test_every_chosen_source_with_something_to_read_is_thought_about():
    named = ["calendar", "documents", "finance", "health", "notes", "tasks"]
    plan = {"team": True, "named": named}
    assert [source for source, _ in thinkers(plan, [_passage(source, 0) for source in named])] == named
